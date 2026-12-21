from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, Sequence

import numpy as np
from scipy.interpolate import griddata
from scipy.spatial import cKDTree

from .magnetics import axis_from_range
from .models import EstimatedMapFrame, MagneticSample

if TYPE_CHECKING:
    from .sgp_bridge import SgpWorkerClient


class EstimatedMapProvider(Protocol):
    def reset(self) -> None: ...

    def update(self, samples: Sequence[MagneticSample]) -> None: ...

    def snapshot(self, altitude_m: float, simulation_time_s: float) -> EstimatedMapFrame: ...


def sgp_map_axes(config: dict[str, Any]) -> tuple[np.ndarray, np.ndarray]:
    """Shared worker/display lattice, including an exact final DEM boundary."""
    step = float(config["mapping"].get("grid_step_m", 8.0))
    def axis(spec):
        start, stop = float(spec[0]), float(spec[1])
        if not np.isfinite([start, stop, step]).all() or stop <= start or step <= 0:
            raise ValueError("SGP地图范围与步长必须有限、递增且为正")
        values = start + np.arange(int(np.floor((stop-start)/step+1e-9))+1) * step
        if values[-1] < stop-1e-9:
            values = np.append(values, stop)
        return values
    field = config["field_volume"]
    return axis(field["x_range_m"]), axis(field["y_range_m"])


class ObservedSampleMapProvider:
    """V1 display-only map based solely on collected measurements.

    It uses linear interpolation and masks regions farther than the configured
    influence radius. It is not presented as the project's final mapping method.
    """

    def __init__(self, config: dict[str, Any]):
        mapping_cfg = config["mapping"]
        field_cfg = config["field_volume"]
        step = float(mapping_cfg.get("grid_step_m", 4.0))
        self.x_m = axis_from_range([field_cfg["x_range_m"][0], field_cfg["x_range_m"][1], step])
        self.y_m = axis_from_range([field_cfg["y_range_m"][0], field_cfg["y_range_m"][1], step])
        self.component = str(mapping_cfg.get("component", "tmi"))
        self.max_influence_radius_m = float(mapping_cfg.get("max_influence_radius_m", 22.0))
        self.samples: list[MagneticSample] = []

    def reset(self) -> None:
        self.samples.clear()

    def update(self, samples: Sequence[MagneticSample]) -> None:
        self.samples.extend(sample for sample in samples if sample.valid)

    def _sample_value(self, sample: MagneticSample) -> float:
        if self.component == "tmi_total":
            value = float(sample.tmi_total_nt)
            if np.isfinite(value):
                return value
            return float(np.linalg.norm(sample.b_total_sensor_nt))
        return float(sample.tmi_anomaly_nt)

    def snapshot(self, altitude_m: float, simulation_time_s: float) -> EstimatedMapFrame:
        xx, yy = np.meshgrid(self.x_m, self.y_m)
        mean = np.full(xx.shape, np.nan, dtype=float)
        uncertainty = np.full(xx.shape, np.nan, dtype=float)
        valid_mask = np.zeros(xx.shape, dtype=bool)
        if len(self.samples) >= 3:
            points = np.asarray([sample.position_world_m[:2] for sample in self.samples], dtype=float)
            values = np.asarray([self._sample_value(sample) for sample in self.samples], dtype=float)
            unique_points, unique_indices = np.unique(points, axis=0, return_index=True)
            unique_values = values[unique_indices]
            if unique_points.shape[0] >= 3:
                try:
                    mean = griddata(unique_points, unique_values, (xx, yy), method="linear")
                except Exception:
                    mean = np.full(xx.shape, np.nan, dtype=float)
                tree = cKDTree(unique_points)
                distance, _ = tree.query(np.column_stack([xx.ravel(), yy.ravel()]), k=1)
                distance = distance.reshape(xx.shape)
                valid_mask = np.isfinite(mean) & (distance <= self.max_influence_radius_m)
                mean[~valid_mask] = np.nan
                uncertainty = distance / self.max_influence_radius_m
                uncertainty[~valid_mask] = np.nan

        return EstimatedMapFrame(
            x_m=self.x_m,
            y_m=self.y_m,
            altitude_m=float(altitude_m),
            component=self.component,
            mean_nt=mean,
            uncertainty_nt=uncertainty,
            valid_mask=valid_mask,
            timestamp_s=float(simulation_time_s),
            source_name="ObservedSampleMapProvider / V1占位重建",
            metadata={"formal_algorithm": False, "sample_count": len(self.samples)},
        )


class SgpEstimatedMapProvider:
    """Live map view backed by the causal RegionalSparseMap in SGP-Tools."""

    def __init__(self, config: dict[str, Any], runtime: "SgpWorkerClient"):
        mapping_cfg = config["mapping"]
        field_cfg = config["field_volume"]
        step = float(mapping_cfg.get("grid_step_m", 8.0))
        self.x_m, self.y_m = sgp_map_axes(config)
        self.runtime = runtime
        self.component = str(mapping_cfg.get("component", "tmi"))
        self.pending_samples: list[MagneticSample] = []
        self.last_error = ""

    def reset(self) -> None:
        self.pending_samples.clear()
        self.last_error = ""

    def update(self, samples: Sequence[MagneticSample]) -> None:
        self.pending_samples.extend(samples)

    def snapshot(self, altitude_m: float, simulation_time_s: float) -> EstimatedMapFrame:
        if self.runtime.initialized and not self.runtime.planning_active:
            try:
                pending = tuple(self.pending_samples)
                self.runtime.update(pending)
                self.pending_samples.clear()
                self.last_error = ""
            except Exception as exc:
                self.last_error = str(exc)

        payload = self.runtime.latest_map
        shape = (self.y_m.size, self.x_m.size)
        mean = np.full(shape, np.nan, dtype=float)
        uncertainty = np.full(shape, np.nan, dtype=float)
        valid_mask = np.zeros(shape, dtype=bool)
        metadata: dict[str, Any] = {
            "formal_algorithm": True,
            "provider": "SGP-Tools RegionalSparseMap",
            "sample_count": 0,
            "model_version": 0,
            "error": self.last_error,
        }
        if payload:
            payload_x = np.asarray(payload.get("x_m", []), dtype=float)
            payload_y = np.asarray(payload.get("y_m", []), dtype=float)
            payload_mean = np.asarray(payload.get("mean_nt", []), dtype=float)
            payload_std = np.asarray(payload.get("std_nt", []), dtype=float)
            expected = (payload_y.size, payload_x.size)
            if payload_mean.shape == expected and expected == shape:
                mean = payload_mean
                if payload_std.shape == shape:
                    uncertainty = payload_std
                if bool(payload.get("valid", False)):
                    valid_mask = np.isfinite(mean)
                mean[~valid_mask] = np.nan
                uncertainty[~valid_mask] = np.nan
            else:
                metadata["error"] = f"SGP地图网格不一致：返回{payload_mean.shape}，界面{shape}"
            metadata.update(
                {
                    "sample_count": int(payload.get("sample_count", 0)),
                    "model_version": int(payload.get("model_version", 0)),
                    "observation_cutoff_s": float(
                        payload.get("observation_cutoff_s", 0.0)
                    ),
                }
            )

        return EstimatedMapFrame(
            x_m=self.x_m,
            y_m=self.y_m,
            altitude_m=float(altitude_m),
            component=self.component,
            mean_nt=mean,
            uncertainty_nt=uncertainty,
            valid_mask=valid_mask,
            timestamp_s=float(simulation_time_s),
            source_name="SGP-Tools 在线稀疏高斯过程地图",
            metadata=metadata,
        )


def create_estimated_map_provider(
    config: dict[str, Any],
    sgp_runtime: "SgpWorkerClient | None" = None,
) -> EstimatedMapProvider:
    provider = str(config["mapping"].get("provider", "observed_samples"))
    if provider == "observed_samples":
        return ObservedSampleMapProvider(config)
    if provider == "sgp":
        if sgp_runtime is None:
            raise ValueError("SGP map provider requires a worker runtime")
        return SgpEstimatedMapProvider(config, sgp_runtime)
    raise ValueError(f"Unknown estimated map provider: {provider}")
