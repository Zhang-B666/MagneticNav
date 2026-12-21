from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.interpolate import RegularGridInterpolator


FloatArray = NDArray[np.floating]


@dataclass(frozen=True)
class TerrainModel:
    x_m: FloatArray
    y_m: FloatArray
    elevation_m: FloatArray
    source_name: str
    crs_wkt: str = "LOCAL_ENU"
    source_path: Path | None = None
    texture_path: Path | None = None
    texture_rgb: NDArray[np.uint8] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.elevation_m.shape != (self.y_m.size, self.x_m.size):
            raise ValueError("elevation_m must have shape (len(y_m), len(x_m))")
        if np.any(np.diff(self.x_m) <= 0) or np.any(np.diff(self.y_m) <= 0):
            raise ValueError("terrain axes must be strictly increasing")
        if self.texture_rgb is not None:
            if self.texture_rgb.ndim != 3 or self.texture_rgb.shape[2] not in {3, 4}:
                raise ValueError("texture_rgb must be an H x W x 3/4 image")

    @property
    def is_real(self) -> bool:
        return bool(self.metadata.get("is_real", False))

    @property
    def bounds(self) -> tuple[float, float, float, float, float, float]:
        return (
            float(self.x_m[0]),
            float(self.x_m[-1]),
            float(self.y_m[0]),
            float(self.y_m[-1]),
            float(np.nanmin(self.elevation_m)),
            float(np.nanmax(self.elevation_m)),
        )

    def height_at(self, x_m: float, y_m: float) -> float:
        interpolator = RegularGridInterpolator(
            (self.y_m, self.x_m),
            self.elevation_m,
            bounds_error=False,
            fill_value=np.nan,
        )
        return float(interpolator([[y_m, x_m]])[0])


@dataclass(frozen=True)
class OreBody:
    id: str
    shape: str
    center_enu_m: FloatArray
    dimensions_m: FloatArray
    euler_deg: FloatArray
    susceptibility_si: float
    remanent_magnetization_enu_am: FloatArray = field(
        default_factory=lambda: np.zeros(3, dtype=float)
    )
    color: str = "#ff6b35"

    @property
    def semi_axes_m(self) -> FloatArray:
        return np.asarray(self.dimensions_m, dtype=float) / 2.0


@dataclass(frozen=True)
class FieldSample:
    position_world_m: FloatArray
    b_anomaly_world_nt: FloatArray
    tmi_anomaly_nt: float
    valid: bool
    reason: str = ""


@dataclass
class MagneticFieldVolume:
    x_m: FloatArray
    y_m: FloatArray
    z_m: FloatArray
    bx_anom_nt: FloatArray
    by_anom_nt: FloatArray
    bz_anom_nt: FloatArray
    tmi_anom_nt: FloatArray
    background_field_world_nt: FloatArray
    backend: str
    background_intensity_gradient_nt_per_m: FloatArray = field(
        default_factory=lambda: np.zeros(3, dtype=float)
    )
    metadata: dict[str, Any] = field(default_factory=dict)
    _interpolators: dict[str, RegularGridInterpolator] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        expected = (self.z_m.size, self.y_m.size, self.x_m.size)
        arrays = {
            "bx": self.bx_anom_nt,
            "by": self.by_anom_nt,
            "bz": self.bz_anom_nt,
            "tmi": self.tmi_anom_nt,
        }
        for name, values in arrays.items():
            if values.shape != expected:
                raise ValueError(f"{name} field has shape {values.shape}, expected {expected}")
        self.background_field_world_nt = np.asarray(
            self.background_field_world_nt, dtype=float
        ).reshape(3)
        self.background_intensity_gradient_nt_per_m = np.asarray(
            self.background_intensity_gradient_nt_per_m, dtype=float
        ).reshape(3)
        self._interpolators = {
            name: RegularGridInterpolator(
                (self.z_m, self.y_m, self.x_m),
                values,
                bounds_error=False,
                fill_value=np.nan,
                method=self.metadata.get('interpolation_method','linear'),
            )
            for name, values in arrays.items()
        }

    def sample_world(self, position_enu_m: FloatArray) -> FieldSample:
        position = np.asarray(position_enu_m, dtype=float)
        query = np.asarray([[position[2], position[1], position[0]]])
        if self.metadata.get('vertical_coordinate') == 'agl':
            if not hasattr(self,'_corridor_ground'):
                if self.metadata.get('coordinate_reference')=='cubic_dem':
                    from .corridor_coordinates import coordinate_ground
                    self._corridor_ground=coordinate_ground(self.metadata['ground_dem_path'])
                else:
                    with np.load(self.metadata['ground_dem_path'],allow_pickle=False) as dem:
                        self._corridor_ground=RegularGridInterpolator((dem['y_m'],dem['x_m']),dem['elevation_m'],bounds_error=False,fill_value=np.nan)
            query[0,0]-=float(self._corridor_ground(position[[1,0]])[0])
        values = {name: float(interpolator(query)[0]) for name, interpolator in self._interpolators.items()}
        valid = bool(np.all(np.isfinite(list(values.values()))))
        return FieldSample(
            position_world_m=position,
            b_anomaly_world_nt=np.array([values["bx"], values["by"], values["bz"]], dtype=float),
            tmi_anomaly_nt=values["tmi"],
            valid=valid,
            reason="" if valid else "OUT_OF_FIELD",
        )

    def background_intensity_at(self, position_enu_m: FloatArray) -> FloatArray:
        """Regional geomagnetic main-field magnitude at one or more ENU points."""
        position = np.asarray(position_enu_m, dtype=float)
        base = float(np.linalg.norm(self.background_field_world_nt))
        return base + np.sum(
            position * self.background_intensity_gradient_nt_per_m, axis=-1
        )

    def background_field_at(self, position_enu_m: FloatArray) -> FloatArray:
        """Regional background vector with fixed direction and varying magnitude."""
        position = np.asarray(position_enu_m, dtype=float)
        base = float(np.linalg.norm(self.background_field_world_nt))
        direction = self.background_field_world_nt / max(base, 1e-12)
        intensity = np.asarray(self.background_intensity_at(position), dtype=float)
        return intensity[..., None] * direction

    def horizontal_slice(self, altitude_m: float, component: str = "tmi") -> FloatArray:
        if component == "tmi_total":
            xx, yy = np.meshgrid(self.x_m, self.y_m)
            world_points = np.column_stack(
                [xx.ravel(), yy.ravel(), np.full(xx.size, altitude_m, dtype=float)]
            )
            interpolation_points = np.column_stack(
                [world_points[:, 2], world_points[:, 1], world_points[:, 0]]
            )
            anomaly = np.column_stack(
                [self._interpolators[name](interpolation_points) for name in ("bx", "by", "bz")]
            )
            total = self.background_field_at(world_points) + anomaly
            return np.linalg.norm(total, axis=1).reshape(yy.shape)
        if component not in self._interpolators:
            raise KeyError(f"Unknown field component: {component}")
        xx, yy = np.meshgrid(self.x_m, self.y_m)
        points = np.column_stack(
            [
                np.full(xx.size, altitude_m, dtype=float),
                yy.ravel(),
                xx.ravel(),
            ]
        )
        return self._interpolators[component](points).reshape(yy.shape)

    def save_npz(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            path,
            x_m=self.x_m,
            y_m=self.y_m,
            z_m=self.z_m,
            bx_anom_nt=self.bx_anom_nt,
            by_anom_nt=self.by_anom_nt,
            bz_anom_nt=self.bz_anom_nt,
            tmi_anom_nt=self.tmi_anom_nt,
            background_field_world_nt=self.background_field_world_nt,
            background_intensity_gradient_nt_per_m=self.background_intensity_gradient_nt_per_m,
            backend=np.asarray(self.backend),
            metadata_json=np.asarray(
                json.dumps(self.metadata, ensure_ascii=False, sort_keys=True)
            ),
        )

    @classmethod
    def load_npz(cls, path: Path, metadata: dict[str, Any] | None = None) -> "MagneticFieldVolume":
        with np.load(path, allow_pickle=False) as data:
            stored_metadata = (
                json.loads(str(data["metadata_json"]))
                if "metadata_json" in data
                else {}
            )
            stored_metadata.update(metadata or {})
            return cls(
                x_m=data["x_m"],
                y_m=data["y_m"],
                z_m=data["z_m"],
                bx_anom_nt=data["bx_anom_nt"],
                by_anom_nt=data["by_anom_nt"],
                bz_anom_nt=data["bz_anom_nt"],
                tmi_anom_nt=data["tmi_anom_nt"],
                background_field_world_nt=data["background_field_world_nt"],
                backend=str(data["backend"]),
                background_intensity_gradient_nt_per_m=(
                    data["background_intensity_gradient_nt_per_m"]
                    if "background_intensity_gradient_nt_per_m" in data
                    else np.zeros(3, dtype=float)
                ),
                metadata=stored_metadata,
            )


@dataclass(frozen=True)
class DroneState:
    timestamp_s: float
    position_world_m: FloatArray
    orientation_world_xyzw: FloatArray
    velocity_world_mps: FloatArray
    angular_velocity_world_rps: FloatArray


@dataclass(frozen=True)
class MagneticSample:
    timestamp_s: float
    sensor_id: str
    frame_id: str
    position_world_m: FloatArray
    orientation_world_xyzw: FloatArray
    b_anomaly_world_nt: FloatArray
    b_total_sensor_nt: FloatArray
    tmi_anomaly_nt: float
    valid: bool
    tmi_total_nt: float = float("nan")
    quality_flags: tuple[str, ...] = ()
    covariance_t2: FloatArray | None = None


@dataclass(frozen=True)
class TrajectoryCommand:
    waypoints_m: FloatArray
    speed_mps: float = 3.0
    valid_until_s: float | None = None
    action_id: str = ''
    terminal_yaw_rad: float | None = None
    terminal_policy: str = 'hold_heading'
    terminal_dwell_s: float = 0.0


@dataclass(frozen=True)
class EstimatedMapFrame:
    x_m: FloatArray
    y_m: FloatArray
    altitude_m: float
    component: str
    mean_nt: FloatArray
    uncertainty_nt: FloatArray | None
    valid_mask: NDArray[np.bool_]
    timestamp_s: float
    source_name: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SimulationSnapshot:
    state: str
    simulation_time_s: float
    drone_state: DroneState
    trajectory_m: FloatArray
    samples: tuple[MagneticSample, ...]
    truth_map_nt: FloatArray
    estimated_map: EstimatedMapFrame
    map_altitude_m: float
    current_waypoint_index: int
    total_waypoints: int
