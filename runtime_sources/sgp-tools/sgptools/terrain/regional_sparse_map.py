"""Bounded-memory regional sparse mapping for long aeromagnetic missions."""

from __future__ import annotations

import json
import math
import tempfile
import threading
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from time import monotonic
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np
from scipy.optimize import minimize
from shapely.geometry import Point, Polygon

from .online_sparse_mapper import (
    OnlineVariationalSparseGP,
    SparseMapperSpec,
    _kernel_matrix,
    _select_centers,
)
from .platform import ModelSnapshot, ObservationBatch


TileIndex = Tuple[int, int]


@dataclass(frozen=True)
class RegionalSparseMapSpec:
    """Resource budgets and adaptation policy for a tiled online map."""

    mapper: SparseMapperSpec = SparseMapperSpec(kernel="rbf", center_rule="farthest")
    noise_variance: float = 0.01
    reference_z: float = 1.0
    tile_size: Optional[float] = None
    tile_overlap: Optional[float] = None
    inducing_per_tile: int = 64
    global_inducing: int = 128
    active_radius: int = 1
    max_active_tiles: int = 9
    tile_history_limit: int = 512
    global_history_limit: int = 2048
    shadow_min_observations: int = 64
    shadow_max_iterations: int = 25
    shadow_validation_fraction: float = 0.2
    shadow_min_nlpd_improvement: float = 1e-4
    shadow_min_calibration_improvement: float = 1e-3
    shadow_max_nlpd_degradation: float = 0.02
    shadow_max_calibration_degradation: float = 0.05
    shadow_max_parameter_ratio: float = 2.0
    max_shadow_version_lag: int = 2
    max_condition_number: float = 1e12
    persistence_directory: Optional[str] = None

    @property
    def resolved_tile_size(self) -> float:
        return float(self.tile_size or (8.0 * self.mapper.lengthscale_xy))

    @property
    def resolved_overlap(self) -> float:
        value = float(self.tile_overlap or self.mapper.lengthscale_xy)
        if not 0.0 <= value < self.resolved_tile_size:
            raise ValueError("tile overlap must be non-negative and smaller than tile size")
        return value


@dataclass
class _Tile:
    index: TileIndex
    mapper: OnlineVariationalSparseGP
    X: np.ndarray
    residual_y: np.ndarray
    timestamps_s: np.ndarray
    raw_y: Optional[np.ndarray] = None
    last_access: int = 0


@dataclass(frozen=True)
class ShadowUpdateReport:
    requested_version: int
    accepted: bool
    baseline_nlpd: float
    candidate_nlpd: float
    reason: str
    lengthscale_xy: float
    lengthscale_z: float
    kernel_variance: float
    noise_variance: float
    optimizer_iterations: int
    elapsed_s: float
    baseline_calibration_error: float = math.inf
    candidate_calibration_error: float = math.inf


@dataclass
class _ShadowCandidate:
    requested_version: int
    report: ShadowUpdateReport
    mapper_spec: SparseMapperSpec
    noise_variance: float
    global_mapper: Optional[OnlineVariationalSparseGP]
    tile_mappers: Dict[TileIndex, OnlineVariationalSparseGP]


def _bounded_append(old: np.ndarray, new: np.ndarray, limit: int) -> np.ndarray:
    combined = np.concatenate((old, new), axis=0)
    return combined[-max(int(limit), 1):]


def _safe_nlml(parameters: np.ndarray, X: np.ndarray, y: np.ndarray, template: SparseMapperSpec) -> float:
    try:
        length_xy, length_z, variance, noise = np.exp(np.asarray(parameters, dtype=np.float64))
        spec = replace(
            template, lengthscale_xy=float(length_xy), lengthscale_z=float(length_z),
            kernel_variance=float(variance),
        )
        covariance = _kernel_matrix(X, X, spec)
        covariance += (float(noise) + 1e-7) * np.eye(len(X))
        chol = np.linalg.cholesky(covariance)
        alpha = np.linalg.solve(chol.T, np.linalg.solve(chol, y))
        return float(
            0.5 * np.sum(y * alpha)
            + np.sum(np.log(np.diag(chol)))
            + 0.5 * len(X) * np.log(2.0 * np.pi)
        ) / max(len(X), 1)
    except (FloatingPointError, ValueError, np.linalg.LinAlgError):
        return 1e30


def _adaptive_inducing_centers(
    existing: np.ndarray,
    observations: np.ndarray,
    posterior: OnlineVariationalSparseGP,
    count: int,
) -> np.ndarray:
    """Select centers by posterior leverage, density and spatial novelty."""
    candidates = np.unique(np.vstack((existing, observations)), axis=0)
    count = min(max(int(count), 1), len(candidates))
    _, variance = posterior.predict(candidates, with_variance=True)
    leverage = variance.reshape(-1)
    leverage = (leverage - leverage.min()) / max(float(np.ptp(leverage)), 1e-12)
    cell_size = max(posterior.spec.lengthscale_xy * 0.5, 1e-9)
    cells = np.floor(candidates[:, :2] / cell_size).astype(np.int64)
    observation_cells = np.floor(observations[:, :2] / cell_size).astype(np.int64)
    cell_counts: Dict[Tuple[int, int], int] = {}
    for cell in observation_cells:
        key = (int(cell[0]), int(cell[1]))
        cell_counts[key] = cell_counts.get(key, 0) + 1
    density = np.asarray([
        math.log1p(cell_counts.get((int(cell[0]), int(cell[1])), 0)) for cell in cells
    ])
    density /= max(float(np.max(density)), 1e-12)
    chosen = [int(np.argmax(0.65 * leverage + 0.35 * density))]
    nearest = np.linalg.norm(candidates - candidates[chosen[0]], axis=1)
    span = max(float(np.linalg.norm(np.ptp(candidates, axis=0))), 1e-12)
    for _ in range(1, count):
        novelty = np.minimum(nearest / span, 1.0)
        utility = 0.45 * leverage + 0.20 * density + 0.35 * novelty
        utility[np.asarray(chosen)] = -np.inf
        index = int(np.argmax(utility))
        chosen.append(index)
        nearest = np.minimum(nearest, np.linalg.norm(candidates - candidates[index], axis=1))
    return candidates[np.asarray(chosen)].copy()


class RegionalSparseMap:
    """Global trend plus overlapping local sparse residual experts.

    Only a bounded LRU set of local experts remains resident.  Every update is
    causal; ``observation_cutoff_time_s`` is the latest capture time accepted
    by this instance and is copied into every :class:`ModelSnapshot`.
    """

    def __init__(
        self,
        mission_polygon_enu_m: np.ndarray,
        spec: RegionalSparseMapSpec,
        reference_surface: Optional[Callable[[np.ndarray], np.ndarray]] = None,
    ):
        self.spec = spec
        self._polygon_vertices = np.asarray(mission_polygon_enu_m, dtype=np.float64).reshape(-1, 2)
        if len(self._polygon_vertices) < 3:
            raise ValueError("mission polygon requires at least three vertices")
        self._polygon = Polygon(self._polygon_vertices)
        if not self._polygon.is_valid or self._polygon.area <= 0.0:
            raise ValueError("mission polygon must be a valid positive-area polygon")
        xmin, ymin, xmax, ymax = self._polygon.bounds
        self._origin = np.array([xmin, ymin], dtype=np.float64)
        self._reference_surface = reference_surface
        self._stride = spec.resolved_tile_size - spec.resolved_overlap
        self._active: "OrderedDict[TileIndex, _Tile]" = OrderedDict()
        self._version = 0
        self._num_observations = 0
        self._cutoff_time_s = -math.inf
        self._access_counter = 0
        self._lock = threading.RLock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sgptools-shadow-map")
        self._shadow_future: Optional[Future] = None
        self._last_shadow_report: Optional[ShadowUpdateReport] = None
        self._temporary_persistence = None
        if spec.persistence_directory is None:
            self._temporary_persistence = tempfile.TemporaryDirectory(prefix="sgptools-regional-")
            self._persist_dir = Path(self._temporary_persistence.name)
        else:
            self._persist_dir = Path(spec.persistence_directory)
        self._persist_dir.mkdir(parents=True, exist_ok=True)
        self._current_mapper_spec = spec.mapper
        self._current_noise_variance = spec.noise_variance

        global_domain = self._generate_polygon_domain(max(12, int(math.ceil(math.sqrt(spec.global_inducing)))))
        self._global = OnlineVariationalSparseGP(
            global_domain,
            num_inducing=min(spec.global_inducing, len(global_domain)),
            noise_variance=spec.noise_variance,
            spec=spec.mapper,
        )
        self._global_X = np.empty((0, 3), dtype=np.float64)
        self._global_y = np.empty((0, 1), dtype=np.float64)
        self._global_t = np.empty(0, dtype=np.float64)

    @property
    def version(self) -> int:
        return self._version

    @property
    def num_observations(self) -> int:
        return self._num_observations

    @property
    def observation_cutoff_time_s(self) -> float:
        return self._cutoff_time_s

    @property
    def active_tile_ids(self) -> Tuple[str, ...]:
        return tuple(self._tile_id(index) for index in self._active)

    @property
    def resident_tile_count(self) -> int:
        return len(self._active)

    @property
    def resident_history_observations(self) -> int:
        return int(sum(len(tile.X) for tile in self._active.values()))

    @property
    def persisted_tile_count(self) -> int:
        return sum(1 for _ in self._persist_dir.glob("tile_*.npz"))

    @property
    def shadow_update_pending(self) -> bool:
        return self._shadow_future is not None and not self._shadow_future.done()

    @property
    def last_shadow_report(self) -> Optional[ShadowUpdateReport]:
        return self._last_shadow_report

    def _generate_polygon_domain(self, resolution: int) -> np.ndarray:
        xmin, ymin, xmax, ymax = self._polygon.bounds
        x = np.linspace(xmin, xmax, max(int(resolution), 2))
        y = np.linspace(ymin, ymax, max(int(resolution), 2))
        xx, yy = np.meshgrid(x, y, indexing="ij")
        xy = np.column_stack((xx.ravel(), yy.ravel()))
        mask = np.array([self._polygon.covers(Point(point)) for point in xy])
        selected = xy[mask]
        if not len(selected):
            selected = self._polygon_vertices.copy()
        return self._reference_xyz(selected)

    def _reference_xyz(self, xy: np.ndarray) -> np.ndarray:
        xy = np.asarray(xy, dtype=np.float64).reshape(-1, 2)
        if self._reference_surface is None:
            z = np.full(len(xy), self.spec.reference_z)
        else:
            z = np.asarray(self._reference_surface(xy), dtype=np.float64).reshape(-1)
            if len(z) != len(xy):
                raise ValueError("reference surface must return one elevation per xy point")
        return np.column_stack((xy, z))

    def objective_points(self, resolution: int = 24, bounds: Optional[Sequence[float]] = None) -> np.ndarray:
        """Lazily generate unlabeled planning inputs from the mission geometry."""
        if bounds is None:
            xmin, ymin, xmax, ymax = self._polygon.bounds
        else:
            xmin, xmax, ymin, ymax = map(float, bounds)
        x = np.linspace(xmin, xmax, max(int(resolution), 2))
        y = np.linspace(ymin, ymax, max(int(resolution), 2))
        xx, yy = np.meshgrid(x, y, indexing="ij")
        xy = np.column_stack((xx.ravel(), yy.ravel()))
        mask = np.array([self._polygon.covers(Point(point)) for point in xy])
        xy = xy[mask]
        return self._reference_xyz(xy)

    def _tile_id(self, index: TileIndex) -> str:
        return f"{index[0]}_{index[1]}"

    def _tile_path(self, index: TileIndex) -> Optional[Path]:
        return self._persist_dir / f"tile_{self._tile_id(index)}.npz"

    def _tile_bounds(self, index: TileIndex) -> Tuple[float, float, float, float]:
        start = self._origin + np.asarray(index, dtype=np.float64) * self._stride
        size = self.spec.resolved_tile_size
        return float(start[0]), float(start[0] + size), float(start[1]), float(start[1] + size)

    def _candidate_indices(self, xy: np.ndarray) -> List[TileIndex]:
        base = np.floor((np.asarray(xy, dtype=np.float64) - self._origin) / self._stride).astype(int)
        result = []
        for i in range(base[0] - 1, base[0] + 2):
            for j in range(base[1] - 1, base[1] + 2):
                xmin, xmax, ymin, ymax = self._tile_bounds((i, j))
                if xmin - 1e-12 <= xy[0] <= xmax + 1e-12 and ymin - 1e-12 <= xy[1] <= ymax + 1e-12:
                    result.append((i, j))
        return result

    def _new_tile(self, index: TileIndex) -> _Tile:
        xmin, xmax, ymin, ymax = self._tile_bounds(index)
        side = max(2, int(math.ceil(math.sqrt(self.spec.inducing_per_tile))))
        xx, yy = np.meshgrid(np.linspace(xmin, xmax, side), np.linspace(ymin, ymax, side), indexing="ij")
        domain = self._reference_xyz(np.column_stack((xx.ravel(), yy.ravel())))
        mapper = OnlineVariationalSparseGP(
            domain,
            min(self.spec.inducing_per_tile, len(domain)),
            self._current_noise_variance,
            self._current_mapper_spec,
        )
        return _Tile(index, mapper, np.empty((0, 3)), np.empty((0, 1)), np.empty(0))

    def _persist_tile(self, tile: _Tile) -> None:
        path = self._tile_path(tile.index)
        state = tile.mapper.state_dict()
        metadata = {
            "index": tile.index,
            "spec": state["spec"],
            "noise_variance": state["noise_variance"],
            "num_updates": state["num_updates"],
            "num_observations": state["num_observations"],
            "total_update_time": state["total_update_time"],
        }
        # Online eviction favors bounded latency over archive size.  Optional
        # compression belongs to the offline product pipeline, not the flight
        # control path.
        np.savez(
            path,
            metadata=np.array(json.dumps(metadata)),
            centers=state["centers"], Lzz=state["Lzz"], precision=state["precision"],
            natural_mean=state["natural_mean"], weights=state["weights"],
            chol_precision=state["chol_precision"], X=tile.X,
            residual_y=tile.residual_y, timestamps_s=tile.timestamps_s,
            raw_y=(tile.raw_y if tile.raw_y is not None else np.empty((0, 1))),
        )

    def _load_tile(self, index: TileIndex) -> _Tile:
        path = self._tile_path(index)
        if not path.exists():
            return self._new_tile(index)
        with np.load(path, allow_pickle=False) as data:
            metadata = json.loads(str(data["metadata"].item()))
            state = {
                "spec": metadata["spec"], "noise_variance": metadata["noise_variance"],
                "centers": data["centers"], "Lzz": data["Lzz"], "precision": data["precision"],
                "natural_mean": data["natural_mean"], "weights": data["weights"],
                "chol_precision": data["chol_precision"], "num_updates": metadata["num_updates"],
                "num_observations": metadata["num_observations"],
                "total_update_time": metadata["total_update_time"],
            }
            residual_y = np.asarray(data["residual_y"]).copy()
            if "raw_y" in data.files and len(data["raw_y"]):
                raw_y = np.asarray(data["raw_y"]).copy()
            else:
                raw_y = residual_y + self._global.predict(
                    np.asarray(data["X"]), with_variance=False
                )
            tile = _Tile(
                index, OnlineVariationalSparseGP.from_state_dict(state),
                np.asarray(data["X"]).copy(), residual_y,
                np.asarray(data["timestamps_s"]).copy(), raw_y,
            )
        if (
            tile.mapper.spec != self._current_mapper_spec
            or not np.isclose(tile.mapper.noise_variance, self._current_noise_variance)
        ):
            rebuilt = OnlineVariationalSparseGP(
                tile.mapper.centers,
                len(tile.mapper.centers),
                self._current_noise_variance,
                self._current_mapper_spec,
            )
            if len(tile.X):
                tile.residual_y = tile.raw_y - self._global.predict(
                    tile.X, with_variance=False
                )
                rebuilt.update(tile.X, tile.residual_y)
            tile.mapper = rebuilt
        return tile

    def _touch(self, index: TileIndex) -> _Tile:
        if index in self._active:
            tile = self._active.pop(index)
        else:
            tile = self._load_tile(index)
        self._access_counter += 1
        tile.last_access = self._access_counter
        self._active[index] = tile
        while len(self._active) > self.spec.max_active_tiles:
            _, evicted = self._active.popitem(last=False)
            self._persist_tile(evicted)
        return tile

    def activate_around(self, position_enu: np.ndarray) -> Tuple[str, ...]:
        xy = np.asarray(position_enu, dtype=np.float64).reshape(-1)[:2]
        base = np.floor((xy - self._origin) / self._stride).astype(int)
        with self._lock:
            for i in range(base[0] - self.spec.active_radius, base[0] + self.spec.active_radius + 1):
                for j in range(base[1] - self.spec.active_radius, base[1] + self.spec.active_radius + 1):
                    self._touch((i, j))
            return self.active_tile_ids

    def update(self, batch: ObservationBatch, standardized_values: Optional[np.ndarray] = None) -> float:
        """Assimilate only quality-valid observations in the supplied batch."""
        start = monotonic()
        mask = batch.valid_mask
        if standardized_values is None:
            values = batch.magnetic_nt
        else:
            values = np.asarray(standardized_values, dtype=np.float64).reshape(-1)
            if len(values) != len(batch):
                raise ValueError("standardized values must match observation batch")
        X = batch.positions_enu_m[mask]
        y = values[mask, None]
        times = batch.timestamps_s[mask]
        if not len(X):
            return 0.0
        with self._lock:
            if np.any(times < self._cutoff_time_s - 1e-12):
                # Capture timestamps may arrive out of order; accepting them is
                # causal, but the snapshot cutoff must remain monotonic.
                pass
            self._global.update(X, y)
            # Local tiles model the residual of the *updated* global map.  The
            # previous order used a stale global prediction and double-counted
            # part of every newly assimilated batch.
            assignments: Dict[TileIndex, List[int]] = {}
            for row_index, row in enumerate(X):
                for index in self._candidate_indices(row[:2]):
                    assignments.setdefault(index, []).append(row_index)
            for index, rows in assignments.items():
                selected = np.asarray(rows, dtype=int)
                tile = self._touch(index)
                tile.X = _bounded_append(tile.X, X[selected], self.spec.tile_history_limit)
                previous_raw = tile.raw_y if tile.raw_y is not None else np.empty((0, 1))
                tile.raw_y = _bounded_append(
                    previous_raw, y[selected], self.spec.tile_history_limit
                )
                tile.timestamps_s = _bounded_append(
                    tile.timestamps_s, times[selected], self.spec.tile_history_limit
                )
            # The additive local maps must all use residuals from the same
            # current global posterior. Rebuild the bounded active set after
            # each global update so historical residuals cannot become stale.
            for tile in self._active.values():
                if not len(tile.X):
                    continue
                if tile.raw_y is None or len(tile.raw_y) != len(tile.X):
                    tile.raw_y = tile.residual_y + self._global.predict(
                        tile.X, with_variance=False
                    )
                tile.residual_y = tile.raw_y - self._global.predict(
                    tile.X, with_variance=False
                )
                rebuilt = OnlineVariationalSparseGP(
                    tile.mapper.centers,
                    len(tile.mapper.centers),
                    self._current_noise_variance,
                    self._current_mapper_spec,
                )
                rebuilt.update(tile.X, tile.residual_y)
                tile.mapper = rebuilt
            self._global_X = _bounded_append(self._global_X, X, self.spec.global_history_limit)
            self._global_y = _bounded_append(self._global_y, y, self.spec.global_history_limit)
            self._global_t = _bounded_append(self._global_t, times, self.spec.global_history_limit)
            self._num_observations += len(X)
            self._cutoff_time_s = max(self._cutoff_time_s, float(np.max(times)))
            self._version += 1
        return monotonic() - start

    def _tile_weight(self, index: TileIndex, xy: np.ndarray) -> np.ndarray:
        xmin, xmax, ymin, ymax = self._tile_bounds(index)
        center = np.array([(xmin + xmax) * 0.5, (ymin + ymax) * 0.5])
        half = self.spec.resolved_tile_size * 0.5
        normalized = np.abs(xy - center[None, :]) / max(half, 1e-12)
        return np.maximum(1.0 - np.max(normalized, axis=1), 0.0) + 1e-9

    def predict(
        self,
        X: np.ndarray,
        with_variance: bool = True,
        mutate_cache: bool = True,
    ):
        """Predict, optionally without changing the flight-critical tile LRU.

        ``mutate_cache=False`` is intended for live visualization and
        diagnostics. It uses resident and already persisted tiles, skips empty
        unseen regions, and therefore cannot evict tiles used by planning.
        """
        X = np.asarray(X, dtype=np.float64).reshape(-1, 3)
        with self._lock:
            global_prediction = self._global.predict(X, with_variance=with_variance)
            if with_variance:
                global_mean, global_variance = global_prediction
            else:
                global_mean = global_prediction
            local_mean = np.zeros((len(X), 1))
            local_variance = np.zeros((len(X), 1))
            weight_sum = np.zeros((len(X), 1))
            weighted_variance_sum = np.zeros((len(X), 1))
            indices = sorted({index for row in X for index in self._candidate_indices(row[:2])})
            for index in indices:
                if mutate_cache:
                    tile = self._touch(index)
                else:
                    tile = self._active.get(index)
                    if tile is None:
                        path = self._tile_path(index)
                        if path is None or not path.exists():
                            continue
                        tile = self._load_tile(index)
                xmin, xmax, ymin, ymax = self._tile_bounds(index)
                mask = (
                    (X[:, 0] >= xmin) & (X[:, 0] <= xmax)
                    & (X[:, 1] >= ymin) & (X[:, 1] <= ymax)
                )
                if not np.any(mask):
                    continue
                weight = self._tile_weight(index, X[mask, :2])[:, None]
                prediction = tile.mapper.predict(X[mask], with_variance=with_variance)
                if with_variance:
                    mean, variance = prediction
                    weighted_variance_sum[mask] += weight * weight * variance
                else:
                    mean = prediction
                local_mean[mask] += weight * mean
                weight_sum[mask] += weight
            available = weight_sum[:, 0] > 0.0
            local_mean[available] /= weight_sum[available]
            mean = global_mean + local_mean
            if not with_variance:
                return mean
            local_variance[available] = weighted_variance_sum[available] / np.maximum(
                weight_sum[available] ** 2, 1e-18
            )
            return mean, np.maximum(global_variance + local_variance, 1e-10)

    def snapshot(self) -> ModelSnapshot:
        with self._lock:
            inducing = {"global": self._global.centers.copy()}
            posterior = {"global": self._global.state_dict()}
            for index, tile in self._active.items():
                tile_id = self._tile_id(index)
                inducing[tile_id] = tile.mapper.centers.copy()
                tile_state = tile.mapper.state_dict()
                xmin, xmax, ymin, ymax = self._tile_bounds(index)
                tile_state["blend_center_xy"] = np.array(
                    [(xmin + xmax) * 0.5, (ymin + ymax) * 0.5], dtype=np.float64
                )
                tile_state["blend_half_size"] = float(self.spec.resolved_tile_size * 0.5)
                posterior[tile_id] = tile_state
            return ModelSnapshot(
                version=self._version,
                observation_cutoff_time_s=self._cutoff_time_s,
                num_observations=self._num_observations,
                active_tile_ids=self.active_tile_ids,
                kernel_parameters={
                    "kernel": self.spec.mapper.kernel,
                    "lengthscale_xy": self._global.spec.lengthscale_xy,
                    "lengthscale_z": self._global.spec.lengthscale_z,
                    "kernel_variance": self._global.spec.kernel_variance,
                    "noise_variance": self._global.noise_variance,
                },
                inducing_points=inducing,
                posterior_states=posterior,
            )

    def request_shadow_update(self) -> bool:
        """Start one background hyperparameter fit if enough causal data exist."""
        with self._lock:
            if self.shadow_update_pending or len(self._global_X) < self.spec.shadow_min_observations:
                return False
            requested_version = self._version
            X = self._global_X.copy()
            y = self._global_y.copy()
            tiles = {
                index: (
                    tile.mapper.centers.copy(), tile.X.copy(),
                    (tile.raw_y.copy() if tile.raw_y is not None else
                     tile.residual_y.copy() + self._global.predict(
                         tile.X, with_variance=False
                     )),
                )
                for index, tile in self._active.items()
            }
            template = self._global.spec
            noise = self._global.noise_variance
            global_centers = self._global.centers.copy()
            self._shadow_future = self._executor.submit(
                self._build_shadow_candidate,
                requested_version, X, y, global_centers, tiles, template, noise,
            )
            return True

    def _build_shadow_candidate(
        self,
        requested_version: int,
        X: np.ndarray,
        y: np.ndarray,
        global_centers: np.ndarray,
        tiles: Mapping[TileIndex, Tuple[np.ndarray, np.ndarray, np.ndarray]],
        template: SparseMapperSpec,
        noise: float,
    ) -> _ShadowCandidate:
        started = monotonic()
        split = max(1, min(len(X) - 1, int(round(len(X) * (1.0 - self.spec.shadow_validation_fraction)))))
        X_train, y_train = X[:split], y[:split]
        X_valid, y_valid = X[split:], y[split:]
        baseline = OnlineVariationalSparseGP(global_centers, len(global_centers), noise, template)
        baseline.update(X_train, y_train)
        baseline_nlpd = baseline.negative_log_predictive_density(X_valid, y_valid)
        baseline_calibration = baseline.predictive_calibration_error(X_valid, y_valid)

        initial = np.log([
            template.lengthscale_xy, template.lengthscale_z,
            template.kernel_variance, max(noise, 1e-7),
        ])
        xmin, ymin, xmax, ymax = self._polygon.bounds
        map_short_side = max(min(xmax - xmin, ymax - ymin), 1e-6)
        lower = np.log([
            0.03 * map_short_side, template.lengthscale_z * 0.25,
            max(template.kernel_variance * 0.1, 1e-6), max(noise * 0.1, 1e-8),
        ])
        upper = np.log([
            0.25 * map_short_side, template.lengthscale_z * 4.0,
            template.kernel_variance * 10.0, min(noise * 10.0 + 1e-6, 2.0),
        ])
        result = minimize(
            _safe_nlml, initial, args=(X_train, y_train, template), method="L-BFGS-B",
            bounds=list(zip(lower, upper)), options={"maxiter": self.spec.shadow_max_iterations},
        )
        length_xy, length_z, kernel_variance, candidate_noise = np.exp(result.x)
        candidate_spec = replace(
            template, lengthscale_xy=float(length_xy), lengthscale_z=float(length_z),
            kernel_variance=float(kernel_variance),
        )
        refreshed_global_centers = _adaptive_inducing_centers(
            global_centers, X_train, baseline, len(global_centers)
        )
        candidate = OnlineVariationalSparseGP(
            refreshed_global_centers,
            len(refreshed_global_centers),
            float(candidate_noise),
            candidate_spec,
        )
        candidate.update(X_train, y_train)
        candidate_nlpd = candidate.negative_log_predictive_density(X_valid, y_valid)
        candidate_calibration = candidate.predictive_calibration_error(X_valid, y_valid)
        nlpd_improved = (
            candidate_nlpd + self.spec.shadow_min_nlpd_improvement < baseline_nlpd
        )
        calibration_improved = (
            candidate_calibration + self.spec.shadow_min_calibration_improvement
            < baseline_calibration
        )
        parameter_ratios = np.array([
            length_xy / template.lengthscale_xy,
            length_z / template.lengthscale_z,
            kernel_variance / template.kernel_variance,
            candidate_noise / noise,
        ])
        ratio_limit = max(float(self.spec.shadow_max_parameter_ratio), 1.0)
        parameters_trusted = bool(np.all(
            (parameter_ratios >= 1.0 / ratio_limit)
            & (parameter_ratios <= ratio_limit)
        ))
        accepted = bool(
            np.isfinite(candidate_nlpd)
            and np.isfinite(candidate_calibration)
            and (nlpd_improved or calibration_improved)
            and candidate_nlpd
            <= baseline_nlpd + self.spec.shadow_max_nlpd_degradation
            and candidate_calibration
            <= baseline_calibration + self.spec.shadow_max_calibration_degradation
            and parameters_trusted
            and candidate.posterior_condition_number <= self.spec.max_condition_number
        )
        if accepted:
            reason = "validated_improvement"
        elif not parameters_trusted:
            reason = "parameter_trust_region"
        else:
            reason = "validation_not_improved"
        final_global = None
        tile_mappers: Dict[TileIndex, OnlineVariationalSparseGP] = {}
        if accepted:
            final_global = OnlineVariationalSparseGP(
                refreshed_global_centers,
                len(refreshed_global_centers),
                float(candidate_noise),
                candidate_spec,
            )
            final_global.update(X, y)
            for index, (centers, tile_X, tile_y) in tiles.items():
                tile_residual = (
                    tile_y - final_global.predict(tile_X, with_variance=False)
                    if len(tile_X) else tile_y
                )
                preliminary = OnlineVariationalSparseGP(
                    centers, len(centers), float(candidate_noise), candidate_spec
                )
                if len(tile_X):
                    preliminary.update(tile_X, tile_residual)
                refreshed_centers = (
                    _adaptive_inducing_centers(
                        centers, tile_X, preliminary, len(centers)
                    ) if len(tile_X) else centers
                )
                mapper = OnlineVariationalSparseGP(
                    refreshed_centers,
                    len(refreshed_centers),
                    float(candidate_noise),
                    candidate_spec,
                )
                if len(tile_X):
                    mapper.update(tile_X, tile_residual)
                if mapper.posterior_condition_number > self.spec.max_condition_number:
                    accepted = False
                    reason = "unstable_tile"
                    break
                tile_mappers[index] = mapper
        report = ShadowUpdateReport(
            requested_version=requested_version,
            accepted=accepted,
            baseline_nlpd=float(baseline_nlpd),
            candidate_nlpd=float(candidate_nlpd),
            reason=reason,
            lengthscale_xy=float(length_xy), lengthscale_z=float(length_z),
            kernel_variance=float(kernel_variance),
            noise_variance=float(candidate_noise),
            optimizer_iterations=int(getattr(result, "nit", 0)),
            elapsed_s=monotonic() - started,
            baseline_calibration_error=float(baseline_calibration),
            candidate_calibration_error=float(candidate_calibration),
        )
        return _ShadowCandidate(
            requested_version, report, candidate_spec, float(candidate_noise),
            final_global if accepted else None, tile_mappers if accepted else {},
        )

    def poll_shadow_update(self) -> Optional[ShadowUpdateReport]:
        """Atomically commit a completed, validated and sufficiently fresh shadow."""
        with self._lock:
            if self._shadow_future is None or not self._shadow_future.done():
                return None
            future = self._shadow_future
            self._shadow_future = None
            try:
                candidate: _ShadowCandidate = future.result()
            except Exception as exc:  # pragma: no cover - defensive worker boundary
                report = ShadowUpdateReport(
                    self._version, False, math.inf, math.inf,
                    f"worker_error:{type(exc).__name__}",
                    self._global.spec.lengthscale_xy, self._global.spec.lengthscale_z,
                    self._global.spec.kernel_variance,
                    self._global.noise_variance,
                    0,
                    0.0,
                )
                self._last_shadow_report = report
                return report
            lag = self._version - candidate.requested_version
            report = candidate.report
            if report.accepted and lag > self.spec.max_shadow_version_lag:
                report = replace(report, accepted=False, reason="stale_shadow")
            if report.accepted and candidate.global_mapper is not None:
                self._global = candidate.global_mapper
                self._current_mapper_spec = candidate.mapper_spec
                self._current_noise_variance = candidate.noise_variance
                for index, mapper in candidate.tile_mappers.items():
                    if index in self._active:
                        self._active[index].mapper = mapper
                        tile = self._active[index]
                        if tile.raw_y is not None and len(tile.X):
                            tile.residual_y = tile.raw_y - self._global.predict(
                                tile.X, with_variance=False
                            )
                self._version += 1
            self._last_shadow_report = report
            return report

    def flush(self) -> None:
        with self._lock:
            for tile in self._active.values():
                self._persist_tile(tile)

    def close(self) -> None:
        self.flush()
        self._executor.shutdown(wait=False, cancel_futures=True)
        if self._temporary_persistence is not None:
            self._temporary_persistence.cleanup()
            self._temporary_persistence = None

    def __enter__(self) -> "RegionalSparseMap":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()
