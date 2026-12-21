"""Platform-neutral contracts and causal aeromagnetic log preprocessing.

The flight algorithms in :mod:`sgptools.terrain` communicate through the
immutable records in this module.  Keeping simulation truth out of these
records is intentional: the same planner can consume synthetic observations,
recorded flights, or a future ROS/PX4 adapter without acquiring a hidden truth
channel.
"""

from __future__ import annotations

import csv
import heapq
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic
from types import MappingProxyType
from typing import Callable, Iterable, Iterator, Mapping, Optional, Protocol, Sequence, Tuple

import numpy as np


def _readonly_array(value, shape_tail=(), dtype=np.float64) -> np.ndarray:
    array = np.asarray(value, dtype=dtype)
    if shape_tail and (array.ndim < len(shape_tail) or tuple(array.shape[-len(shape_tail):]) != tuple(shape_tail)):
        raise ValueError(f"expected trailing shape {shape_tail}, received {array.shape}")
    result = np.array(array, copy=True)
    result.setflags(write=False)
    return result


def _readonly_mapping(value: Mapping) -> Mapping:
    copied = {}
    for key, item in value.items():
        if isinstance(item, np.ndarray):
            copied[key] = _readonly_array(item)
        elif isinstance(item, Mapping):
            copied[key] = _readonly_mapping(item)
        else:
            copied[key] = item
    return MappingProxyType(copied)


@dataclass(frozen=True)
class ObservationBatch:
    """A delivered batch of timestamped, quality-controlled measurements."""

    timestamps_s: np.ndarray
    positions_enu_m: np.ndarray
    magnetic_nt: np.ndarray
    position_covariance_m2: Optional[np.ndarray] = None
    quality_ok: Optional[np.ndarray] = None
    robot_ids: Optional[np.ndarray] = None
    latitude_deg: Optional[np.ndarray] = None
    longitude_deg: Optional[np.ndarray] = None

    def __post_init__(self) -> None:
        timestamps = _readonly_array(self.timestamps_s).reshape(-1)
        positions = _readonly_array(self.positions_enu_m, (3,)).reshape(-1, 3)
        magnetic = _readonly_array(self.magnetic_nt).reshape(-1)
        count = len(timestamps)
        if len(positions) != count or len(magnetic) != count:
            raise ValueError("timestamps, positions and magnetic values must have equal lengths")
        covariance = self.position_covariance_m2
        if covariance is None:
            covariance_arr = np.zeros((count, 3, 3), dtype=np.float64)
        else:
            covariance_arr = _readonly_array(covariance, (3, 3)).reshape(-1, 3, 3)
            if len(covariance_arr) != count:
                raise ValueError("position covariance length must match observations")
        quality = np.ones(count, dtype=bool) if self.quality_ok is None else np.asarray(self.quality_ok, dtype=bool).reshape(-1)
        robots = np.full(count, "uav-0", dtype="U64") if self.robot_ids is None else np.asarray(self.robot_ids, dtype="U64").reshape(-1)
        if len(quality) != count or len(robots) != count:
            raise ValueError("quality flags and robot ids must match observations")
        quality = np.array(quality, copy=True)
        robots = np.array(robots, copy=True)
        quality.setflags(write=False)
        robots.setflags(write=False)
        object.__setattr__(self, "timestamps_s", timestamps)
        object.__setattr__(self, "positions_enu_m", positions)
        object.__setattr__(self, "magnetic_nt", magnetic)
        object.__setattr__(self, "position_covariance_m2", covariance_arr)
        object.__setattr__(self, "quality_ok", quality)
        object.__setattr__(self, "robot_ids", robots)
        for name in ("latitude_deg", "longitude_deg"):
            value = getattr(self, name)
            if value is not None:
                array = _readonly_array(value).reshape(-1)
                if len(array) != count:
                    raise ValueError(f"{name} must match observations")
                object.__setattr__(self, name, array)

    def __len__(self) -> int:
        return len(self.timestamps_s)

    @property
    def valid_mask(self) -> np.ndarray:
        finite = (
            np.isfinite(self.timestamps_s)
            & np.all(np.isfinite(self.positions_enu_m), axis=1)
            & np.isfinite(self.magnetic_nt)
            & np.all(np.isfinite(self.position_covariance_m2), axis=(1, 2))
        )
        return finite & self.quality_ok

    @property
    def cutoff_time_s(self) -> float:
        return float(np.max(self.timestamps_s)) if len(self) else -math.inf

    def select(self, mask: np.ndarray) -> "ObservationBatch":
        mask = np.asarray(mask, dtype=bool).reshape(-1)
        if len(mask) != len(self):
            raise ValueError("selection mask length mismatch")
        return ObservationBatch(
            self.timestamps_s[mask], self.positions_enu_m[mask], self.magnetic_nt[mask],
            self.position_covariance_m2[mask], self.quality_ok[mask], self.robot_ids[mask],
            None if self.latitude_deg is None else self.latitude_deg[mask],
            None if self.longitude_deg is None else self.longitude_deg[mask],
        )


@dataclass(frozen=True)
class MissionContext:
    """Mission and vehicle constraints available to the online planner."""

    mission_polygon_enu_m: np.ndarray
    return_home_enu_m: np.ndarray
    next_command_monotonic_s: float
    cycle_cap_monotonic_s: float
    no_fly_polygons_enu_m: Tuple[np.ndarray, ...] = ()
    energy_remaining_j: float = math.inf
    reserve_energy_j: float = 0.0
    joules_per_meter: float = 1.0
    joules_per_meter_climb: float = 4.0
    cruise_speed_mps: float = 8.0
    max_vertical_speed_mps: float = math.inf
    min_turn_radius_m: float = 0.0
    max_segment_length_m: float = math.inf
    dem_vertical_sigma_m: float = 0.0
    navigation_vertical_sigma_m: float = 0.0
    dem_timestamp_s: float = 0.0
    current_time_s: float = 0.0
    max_dem_age_s: float = math.inf
    dem_valid: bool = True
    vehicle_id: str = "uav-0"

    def __post_init__(self) -> None:
        polygon = _readonly_array(self.mission_polygon_enu_m, (2,)).reshape(-1, 2)
        if len(polygon) < 3:
            raise ValueError("mission polygon requires at least three vertices")
        home = _readonly_array(self.return_home_enu_m).reshape(-1)
        if home.shape not in ((2,), (3,)):
            raise ValueError("return home must have two or three coordinates")
        no_fly = tuple(_readonly_array(item, (2,)).reshape(-1, 2) for item in self.no_fly_polygons_enu_m)
        if any(len(item) < 3 for item in no_fly):
            raise ValueError("no-fly polygons require at least three vertices")
        object.__setattr__(self, "mission_polygon_enu_m", polygon)
        object.__setattr__(self, "return_home_enu_m", home)
        object.__setattr__(self, "no_fly_polygons_enu_m", no_fly)

    @property
    def hard_deadline_monotonic_s(self) -> float:
        return min(float(self.next_command_monotonic_s), float(self.cycle_cap_monotonic_s))

    @property
    def dem_is_fresh(self) -> bool:
        return bool(self.dem_valid and self.current_time_s - self.dem_timestamp_s <= self.max_dem_age_s)


@dataclass(frozen=True)
class ModelSnapshot:
    """Immutable causal model state handed from mapping to planning."""

    version: int
    observation_cutoff_time_s: float
    num_observations: int
    active_tile_ids: Tuple[str, ...]
    kernel_parameters: Mapping[str, object]
    inducing_points: Mapping[str, np.ndarray]
    posterior_states: Mapping[str, Mapping[str, np.ndarray]]
    created_monotonic_s: float = field(default_factory=monotonic)

    def __post_init__(self) -> None:
        object.__setattr__(self, "active_tile_ids", tuple(self.active_tile_ids))
        object.__setattr__(self, "kernel_parameters", _readonly_mapping(self.kernel_parameters))
        object.__setattr__(self, "inducing_points", _readonly_mapping(self.inducing_points))
        object.__setattr__(self, "posterior_states", _readonly_mapping(self.posterior_states))


@dataclass(frozen=True)
class PlanRequest:
    request_id: int
    current_path_q: np.ndarray
    fixed_count: int
    mission: MissionContext
    model_snapshot: ModelSnapshot
    incumbent_path_q: Optional[np.ndarray] = None
    submitted_monotonic_s: float = field(default_factory=monotonic)
    optimization_enabled: bool = True

    def __post_init__(self) -> None:
        path = _readonly_array(self.current_path_q, (3,)).reshape(-1, 3)
        if not 1 <= int(self.fixed_count) <= len(path):
            raise ValueError("fixed_count must select a non-empty path prefix")
        incumbent = path if self.incumbent_path_q is None else _readonly_array(self.incumbent_path_q, (3,)).reshape(-1, 3)
        if incumbent.shape != path.shape:
            raise ValueError("incumbent path shape must match current path")
        object.__setattr__(self, "current_path_q", path)
        object.__setattr__(self, "incumbent_path_q", incumbent)


@dataclass(frozen=True)
class SafetyReport:
    safe: bool
    violations: Tuple[str, ...]
    warnings: Tuple[str, ...]
    min_clearance_m: float
    max_climb_angle_deg: float
    max_vertical_speed_mps: float
    min_turn_radius_m: float
    path_length_m: float
    predicted_energy_j: float
    effective_min_clearance_m: float


@dataclass(frozen=True)
class PlanResult:
    request_id: int
    path_q: np.ndarray
    objective: float
    initial_objective: float
    gradient_steps: int
    model_version: int
    elapsed_s: float
    deadline_monotonic_s: float
    deadline_met: bool
    improved: bool
    stop_reason: str
    safety: SafetyReport
    gradient_steps_accepted: int = 0
    gradient_budget_s: float = 0.0
    gradient_time_s: float = 0.0
    safety_validation_time_s: float = 0.0
    ipc_time_s: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "path_q", _readonly_array(self.path_q, (3,)).reshape(-1, 3))


class DEMProvider(Protocol):
    bounds: Tuple[float, float, float, float]

    def height_numpy(self, x: np.ndarray, y: np.ndarray) -> np.ndarray: ...

    def height_tf(self, x, y): ...


class ObservationSource(Protocol):
    """Sensor/log adapter boundary used by the algorithm core."""

    def read_available(self, cutoff_time_s: float) -> ObservationBatch: ...


class MissionSource(Protocol):
    """Mission/vehicle state adapter boundary (simulator, replay or ROS2)."""

    def current_context(self) -> MissionContext: ...


class FlightControlSink(Protocol):
    """Publication boundary; first release records plans, later ROS2/PX4 can implement it."""

    def publish_plan(self, result: PlanResult) -> None: ...

    def enter_failsafe(self, reason: str) -> None: ...


class ObservationCorrection(Protocol):
    def __call__(self, positions_enu_m: np.ndarray, timestamps_s: np.ndarray) -> np.ndarray: ...


class OnlineRobustStandardizer:
    """Causal median/MAD scaler backed by a bounded observation window."""

    def __init__(self, max_samples: int = 4096, minimum_scale: float = 1e-6):
        self.max_samples = max(int(max_samples), 16)
        self.minimum_scale = float(minimum_scale)
        self._values = np.empty(0, dtype=np.float64)
        self._frozen = False
        self._fixed_center: Optional[float] = None
        self._fixed_scale: Optional[float] = None

    def update(self, values: np.ndarray) -> None:
        if self._frozen:
            return
        values = np.asarray(values, dtype=np.float64).reshape(-1)
        values = values[np.isfinite(values)]
        if len(values):
            self._values = np.concatenate((self._values, values))[-self.max_samples:]

    @property
    def frozen(self) -> bool:
        return self._frozen

    def freeze(self) -> None:
        """Freeze calibration before values are assimilated by an online GP."""
        if not len(self._values):
            raise ValueError("cannot freeze an empty standardizer")
        self._frozen = True

    def set_frozen(self, center: float, scale: float) -> None:
        """Install the locked original-protocol scaler without retaining labels."""
        center = float(center)
        scale = float(scale)
        if not np.isfinite(center) or not np.isfinite(scale) or scale <= 0.0:
            raise ValueError("frozen standardizer center/scale must be finite and scale positive")
        self._fixed_center = center
        self._fixed_scale = max(scale, self.minimum_scale)
        self._frozen = True

    @property
    def center(self) -> float:
        if self._fixed_center is not None:
            return self._fixed_center
        return float(np.median(self._values)) if len(self._values) else 0.0

    @property
    def scale(self) -> float:
        if self._fixed_scale is not None:
            return self._fixed_scale
        if not len(self._values):
            return 1.0
        mad = float(np.median(np.abs(self._values - self.center)))
        return max(1.4826 * mad, self.minimum_scale)

    def transform(self, values: np.ndarray) -> np.ndarray:
        return (np.asarray(values, dtype=np.float64) - self.center) / self.scale

    def inverse_transform(self, values: np.ndarray) -> np.ndarray:
        return np.asarray(values, dtype=np.float64) * self.scale + self.center


@dataclass(frozen=True)
class MagneticPreprocessorConfig:
    bias_nt: float = 0.0
    scale: float = 1.0
    outlier_mad_threshold: float = 8.0
    minimum_history_for_outliers: int = 25
    freeze_standardizer_after: Optional[int] = None
    maximum_position_std_m: Optional[float] = None


class MagneticPreprocessor:
    """Causal calibration, compensation, correction and robust scaling."""

    def __init__(
        self,
        config: MagneticPreprocessorConfig = MagneticPreprocessorConfig(),
        platform_compensation: Optional[ObservationCorrection] = None,
        base_station_correction: Optional[ObservationCorrection] = None,
        reference_field: Optional[ObservationCorrection] = None,
        standardizer: Optional[OnlineRobustStandardizer] = None,
    ):
        self.config = config
        self.platform_compensation = platform_compensation
        self.base_station_correction = base_station_correction
        self.reference_field = reference_field
        self.standardizer = standardizer or OnlineRobustStandardizer()

    def process(self, batch: ObservationBatch) -> Tuple[ObservationBatch, np.ndarray]:
        calibrated = (batch.magnetic_nt - self.config.bias_nt) * self.config.scale
        for correction in (self.platform_compensation, self.base_station_correction, self.reference_field):
            if correction is not None:
                calibrated = calibrated - np.asarray(
                    correction(batch.positions_enu_m, batch.timestamps_s), dtype=np.float64
                ).reshape(-1)
        quality = np.array(batch.valid_mask, copy=True)
        if self.config.maximum_position_std_m is not None:
            position_std = np.sqrt(np.maximum(
                np.linalg.eigvalsh(batch.position_covariance_m2)[:, -1], 0.0
            ))
            quality &= position_std <= float(self.config.maximum_position_std_m)
        if len(self.standardizer._values) >= self.config.minimum_history_for_outliers:
            robust_z = np.abs((calibrated - self.standardizer.center) / self.standardizer.scale)
            quality &= robust_z <= self.config.outlier_mad_threshold
        accepted = calibrated[quality]
        self.standardizer.update(accepted)
        freeze_after = self.config.freeze_standardizer_after
        if (
            freeze_after is not None
            and not self.standardizer.frozen
            and len(self.standardizer._values) >= int(freeze_after)
        ):
            self.standardizer.freeze()
        processed = ObservationBatch(
            batch.timestamps_s, batch.positions_enu_m, calibrated,
            batch.position_covariance_m2, quality, batch.robot_ids,
            batch.latitude_deg, batch.longitude_deg,
        )
        standardized = self.standardizer.transform(calibrated)
        return processed, standardized


@dataclass(frozen=True)
class ReplayConfig:
    communication_mean_s: float = 0.0
    communication_jitter_s: float = 0.0
    drop_probability: float = 0.0
    outlier_probability: float = 0.0
    outlier_std_nt: float = 100.0
    batch_size: int = 32
    seed: int = 0


class LogReplay:
    """Deterministic delayed, disordered and lossy replay of observation logs."""

    def __init__(self, config: ReplayConfig = ReplayConfig()):
        self.config = config

    @staticmethod
    def from_csv(path: str | Path, origin_lla: Optional[Sequence[float]] = None) -> ObservationBatch:
        rows = []
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            rows.extend(csv.DictReader(handle))
        if not rows:
            return ObservationBatch([], np.empty((0, 3)), [])
        timestamps = np.array([float(row["timestamp_s"]) for row in rows])
        magnetic = np.array([float(row["magnetic_nt"]) for row in rows])
        if all(key in rows[0] for key in ("east_m", "north_m", "up_m")):
            positions = np.array([[float(row["east_m"]), float(row["north_m"]), float(row["up_m"])] for row in rows])
            latitude = longitude = None
        else:
            latitude = np.array([float(row["latitude_deg"]) for row in rows])
            longitude = np.array([float(row["longitude_deg"]) for row in rows])
            altitude = np.array([float(row.get("altitude_m", 0.0)) for row in rows])
            if origin_lla is None:
                origin_lla = (latitude[0], longitude[0], altitude[0])
            positions = geodetic_to_local_enu(latitude, longitude, altitude, origin_lla)
        robots = np.array([row.get("robot_id", "uav-0") for row in rows])
        quality = np.array([row.get("quality_ok", "1").lower() not in {"0", "false", "no"} for row in rows])
        return ObservationBatch(timestamps, positions, magnetic, quality_ok=quality,
                                robot_ids=robots, latitude_deg=latitude, longitude_deg=longitude)

    def batches(self, observations: ObservationBatch) -> Iterator[Tuple[float, ObservationBatch]]:
        rng = np.random.default_rng(self.config.seed)
        queue = []
        serial = 0
        for index in range(len(observations)):
            if rng.random() < self.config.drop_probability:
                continue
            delay = max(0.0, rng.normal(self.config.communication_mean_s, self.config.communication_jitter_s))
            value = float(observations.magnetic_nt[index])
            if rng.random() < self.config.outlier_probability:
                value += float(rng.normal(0.0, self.config.outlier_std_nt))
            heapq.heappush(queue, (float(observations.timestamps_s[index] + delay), serial, index, value))
            serial += 1
        while queue:
            ready = []
            while queue and len(ready) < self.config.batch_size:
                ready.append(heapq.heappop(queue))
            release_time = max(item[0] for item in ready)
            indices = np.array([item[2] for item in ready], dtype=int)
            values = np.array([item[3] for item in ready])
            # The heap already supplies arrival order, which may differ from
            # capture-time order.  Never sort by capture timestamp here.
            batch = ObservationBatch(
                observations.timestamps_s[indices], observations.positions_enu_m[indices], values,
                observations.position_covariance_m2[indices], observations.quality_ok[indices],
                observations.robot_ids[indices],
                None if observations.latitude_deg is None else observations.latitude_deg[indices],
                None if observations.longitude_deg is None else observations.longitude_deg[indices],
            )
            yield release_time, batch


def geodetic_to_local_enu(
    latitude_deg: np.ndarray,
    longitude_deg: np.ndarray,
    altitude_m: np.ndarray,
    origin_lla: Sequence[float],
) -> np.ndarray:
    """Convert a regional flight log to a local tangent-plane approximation."""

    latitude = np.radians(np.asarray(latitude_deg, dtype=np.float64))
    longitude = np.radians(np.asarray(longitude_deg, dtype=np.float64))
    altitude = np.asarray(altitude_m, dtype=np.float64)
    lat0, lon0, alt0 = map(float, origin_lla)
    earth_radius_m = 6_378_137.0
    east = earth_radius_m * (longitude - math.radians(lon0)) * math.cos(math.radians(lat0))
    north = earth_radius_m * (latitude - math.radians(lat0))
    up = altitude - alt0
    return np.column_stack((east, north, up))


class MapProductExporter:
    """Write on-demand regional map products without entering control timing."""

    def __init__(self, output_directory: str | Path):
        self.output_directory = Path(output_directory)
        self.output_directory.mkdir(parents=True, exist_ok=True)

    def export_grid(
        self,
        mapper,
        bounds: Sequence[float],
        resolution: int,
        reference_z,
        stem: str = "aeromagnetic_map",
    ) -> Mapping[str, str]:
        xmin, xmax, ymin, ymax = map(float, bounds)
        resolution = max(int(resolution), 2)
        x = np.linspace(xmin, xmax, resolution)
        # GeoTIFF row zero is the northern/top edge.
        y = np.linspace(ymax, ymin, resolution)
        xx, yy = np.meshgrid(x, y, indexing="xy")
        xy = np.column_stack((xx.ravel(), yy.ravel()))
        if callable(reference_z):
            z = np.asarray(reference_z(xy), dtype=np.float64).reshape(-1)
        else:
            z = np.full(xx.size, float(reference_z))
        if len(z) != len(xy):
            raise ValueError("reference_z callable must return one value per xy point")
        query = np.column_stack((xy, z))
        mean, variance = mapper.predict(query, with_variance=True)
        mean_grid = mean.reshape(resolution, resolution)
        variance_grid = variance.reshape(resolution, resolution)

        csv_path = self.output_directory / f"{stem}.csv"
        with open(csv_path, "w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["east_m", "north_m", "reference_z_m", "mean", "variance"])
            writer.writerows(
                zip(query[:, 0], query[:, 1], query[:, 2], mean[:, 0], variance[:, 0])
            )

        import tifffile

        tif_path = self.output_directory / f"{stem}.tif"
        dx = (xmax - xmin) / (resolution - 1)
        dy = (ymax - ymin) / (resolution - 1)
        citation = "Local ENU aeromagnetic reference surface|"
        geokeys = (
            1, 1, 0, 3,
            1024, 0, 1, 1,
            1025, 0, 1, 1,
            1026, 34737, len(citation), 0,
        )
        tifffile.imwrite(
            tif_path,
            np.stack((mean_grid, variance_grid)).astype(np.float32),
            metadata={"axes": "CYX", "channels": ["mean", "variance"]},
            extratags=[
                (33550, "d", 3, (dx, dy, 0.0), False),
                (33922, "d", 6, (0.0, 0.0, 0.0, xmin, ymax, 0.0), False),
                (34735, "H", len(geokeys), geokeys, False),
                (34737, "s", len(citation), citation, False),
            ],
        )
        metadata_path = self.output_directory / f"{stem}.json"
        metadata_path.write_text(
            json.dumps(
                {
                    "coordinate_frame": "local_ENU",
                    "bounds": [xmin, xmax, ymin, ymax],
                    "resolution": resolution,
                    "reference_z_m": "surface" if callable(reference_z) else float(reference_z),
                    "bands": {"1": "posterior_mean", "2": "posterior_variance"},
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        return {
            "csv": str(csv_path),
            "geotiff": str(tif_path),
            "metadata": str(metadata_path),
        }

    def export_timeline(self, records: Iterable[Mapping[str, object]], stem: str = "timeline") -> str:
        path = self.output_directory / f"{stem}.json"
        path.write_text(json.dumps(list(records), indent=2, default=float), encoding="utf-8")
        return str(path)
