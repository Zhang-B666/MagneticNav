from __future__ import annotations

from itertools import combinations
from typing import Any, Sequence

import numpy as np
from scipy.spatial.transform import Rotation

from .models import DroneState, MagneticFieldVolume, MagneticSample


class VirtualMagnetometer:
    """Configurable three-axis magnetometer mounted on a simulated drone.

    World coordinates use ENU. Quaternions are xyzw and rotate body vectors into
    the world frame.  The returned vector is the raw virtual sensor output after
    mounting, scale/cross-axis, hard-iron bias, random-walk, white-noise,
    quantisation and saturation effects have been applied.
    """

    def __init__(
        self,
        field_volume: MagneticFieldVolume,
        config: dict[str, Any],
        sensor_cfg: dict[str, Any] | None = None,
        sensor_index: int = 0,
    ):
        sensor_cfg = sensor_cfg or config["magnetometer"]
        self.field_volume = field_volume
        self.sensor_id = str(sensor_cfg.get("sensor_id", "survey_mag_0"))
        self.sampling_hz = float(sensor_cfg.get("sampling_hz", 10.0))
        self.lever_arm_body_m = np.asarray(sensor_cfg.get("lever_arm_body_m", [0, 0, 0]), dtype=float)
        mounting_euler = np.asarray(sensor_cfg.get("mounting_euler_deg", [0, 0, 0]), dtype=float)
        # R_BS maps vectors expressed in S into B.
        self.r_body_from_sensor = Rotation.from_euler("xyz", mounting_euler, degrees=True).as_matrix()
        self.error_enabled = bool(sensor_cfg.get("error_enabled", sensor_cfg.get("noise_enabled", False)))
        self.hard_iron_bias_nt = np.asarray(
            sensor_cfg.get("hard_iron_bias_nt", [0.0, 0.0, 0.0]), dtype=float
        )
        scale_ppm = np.asarray(sensor_cfg.get("scale_factor_ppm", [0.0, 0.0, 0.0]), dtype=float)
        self.scale_matrix = np.diag(1.0 + scale_ppm * 1e-6)
        cross_axis_ppm = np.asarray(sensor_cfg.get("cross_axis_ppm", np.zeros((3, 3))), dtype=float)
        if cross_axis_ppm.size == 3:
            xy, xz, yz = cross_axis_ppm.reshape(3)
            cross_axis_ppm = np.array([[0.0, xy, xz], [xy, 0.0, yz], [xz, yz, 0.0]])
        self.cross_axis_matrix = np.eye(3) + cross_axis_ppm.reshape(3, 3) * 1e-6
        self.white_noise_std_nt = float(sensor_cfg.get("white_noise_std_nt", 0.0))
        self.bias_random_walk_std_nt_sqrt_s = float(
            sensor_cfg.get("bias_random_walk_std_nt_sqrt_s", 0.0)
        )
        self.quantization_nt = max(float(sensor_cfg.get("quantization_nt", 0.0)), 0.0)
        self.saturation_nt = max(float(sensor_cfg.get("saturation_nt", 0.0)), 0.0)
        scenario_seed = int(config.get("scenario", {}).get("seed", 0))
        self.rng = np.random.default_rng(int(sensor_cfg.get("seed", scenario_seed + sensor_index)))
        self.bias_walk_nt = np.zeros(3, dtype=float)
        self.next_sample_time_s = 0.0

    def reset(self, start_time_s: float = 0.0) -> None:
        self.next_sample_time_s = float(start_time_s)
        self.bias_walk_nt[:] = 0.0

    def due(self, simulation_time_s: float) -> bool:
        return simulation_time_s + 1e-12 >= self.next_sample_time_s

    def sample(self, drone: DroneState) -> MagneticSample:
        r_world_from_body = Rotation.from_quat(drone.orientation_world_xyzw).as_matrix()
        position_sensor_world = drone.position_world_m + r_world_from_body @ self.lever_arm_body_m
        field = self.field_volume.sample_world(position_sensor_world)
        r_world_from_sensor = r_world_from_body @ self.r_body_from_sensor

        if not field.valid:
            total_sensor = np.full(3, np.nan)
            total_intensity = float("nan")
            flags = (field.reason or "INVALID",)
        else:
            total_world = (
                self.field_volume.background_field_at(position_sensor_world)
                + field.b_anomaly_world_nt
            )
            ideal_sensor = r_world_from_sensor.T @ total_world
            total_sensor = ideal_sensor.copy()
            quality_flags: list[str] = []
            if self.error_enabled:
                dt = 1.0 / self.sampling_hz
                if self.bias_random_walk_std_nt_sqrt_s > 0.0:
                    self.bias_walk_nt += self.rng.normal(
                        0.0,
                        self.bias_random_walk_std_nt_sqrt_s * np.sqrt(dt),
                        size=3,
                    )
                total_sensor = self.cross_axis_matrix @ (self.scale_matrix @ total_sensor)
                total_sensor += self.hard_iron_bias_nt + self.bias_walk_nt
                if self.white_noise_std_nt > 0.0:
                    total_sensor += self.rng.normal(0.0, self.white_noise_std_nt, size=3)
                if self.quantization_nt > 0.0:
                    total_sensor = np.round(total_sensor / self.quantization_nt) * self.quantization_nt
                if self.saturation_nt > 0.0:
                    clipped = np.clip(total_sensor, -self.saturation_nt, self.saturation_nt)
                    if not np.array_equal(clipped, total_sensor):
                        quality_flags.append("SATURATED")
                    total_sensor = clipped
                quality_flags.append("ERROR_MODEL_ACTIVE")
            total_intensity = float(np.linalg.norm(total_sensor))
            measured_anomaly = total_intensity - float(
                self.field_volume.background_intensity_at(position_sensor_world)
            )
            flags = tuple(quality_flags)

        self.next_sample_time_s += 1.0 / self.sampling_hz
        return MagneticSample(
            timestamp_s=drone.timestamp_s,
            sensor_id=self.sensor_id,
            frame_id=f"{self.sensor_id}_frame",
            position_world_m=position_sensor_world,
            orientation_world_xyzw=Rotation.from_matrix(r_world_from_sensor).as_quat(),
            b_anomaly_world_nt=field.b_anomaly_world_nt,
            b_total_sensor_nt=total_sensor,
            tmi_anomaly_nt=field.tmi_anomaly_nt if not field.valid else measured_anomaly,
            valid=field.valid,
            tmi_total_nt=total_intensity,
            quality_flags=flags,
            covariance_t2=np.eye(3, dtype=float) * (self.white_noise_std_nt * 1e-9) ** 2,
        )


class VirtualMagnetometerArray:
    """One or more independently configured magnetometers on the same airframe."""

    def __init__(self, field_volume: MagneticFieldVolume, config: dict[str, Any]):
        sensor_configs = config.get("magnetometers")
        if not isinstance(sensor_configs, list) or not sensor_configs:
            sensor_configs = [config["magnetometer"]]
        self.sensors = [
            VirtualMagnetometer(field_volume, config, item, index)
            for index, item in enumerate(sensor_configs)
        ]

    @property
    def sensor_count(self) -> int:
        return len(self.sensors)

    def reset(self, start_time_s: float = 0.0) -> None:
        for sensor in self.sensors:
            sensor.reset(start_time_s)

    def due(self, simulation_time_s: float) -> bool:
        return any(sensor.due(simulation_time_s) for sensor in self.sensors)

    def sample_due(self, drone: DroneState) -> tuple[MagneticSample, ...]:
        return tuple(sensor.sample(drone) for sensor in self.sensors if sensor.due(drone.timestamp_s))


def paired_tmi_gradients(samples: Sequence[MagneticSample]) -> list[dict[str, Any]]:
    """Build synchronous two-sensor directional TMI gradients for export.

    This is a measurement product only; it does not alter the IPP objective.
    """

    by_time: dict[float, list[MagneticSample]] = {}
    for sample in samples:
        if sample.valid:
            by_time.setdefault(round(float(sample.timestamp_s), 9), []).append(sample)
    records: list[dict[str, Any]] = []
    for timestamp_s, group in sorted(by_time.items()):
        for first, second in combinations(group, 2):
            baseline_vector = second.position_world_m - first.position_world_m
            baseline_m = float(np.linalg.norm(baseline_vector))
            if baseline_m <= 1e-9:
                continue
            records.append(
                {
                    "timestamp_s": timestamp_s,
                    "sensor_a": first.sensor_id,
                    "sensor_b": second.sensor_id,
                    "baseline_m": baseline_m,
                    "baseline_e_m": float(baseline_vector[0]),
                    "baseline_n_m": float(baseline_vector[1]),
                    "baseline_u_m": float(baseline_vector[2]),
                    "tmi_a_nt": float(first.tmi_total_nt),
                    "tmi_b_nt": float(second.tmi_total_nt),
                    "directional_gradient_nt_per_m": float(
                        (second.tmi_total_nt - first.tmi_total_nt) / baseline_m
                    ),
                }
            )
    return records


def to_measurement_epoch(samples, public_model, settings, epoch_uid):
    """Online adapter: only raw scalar readings and public information (R04)."""
    from .source_seeking.contracts import MeasurementEpoch
    valid=[s for s in samples if s.valid and 'SATURATED' not in s.quality_flags]
    if not valid: return None
    times=np.array([s.timestamp_s for s in valid])
    if np.ptp(times)>1e-6: raise ValueError('An epoch must contain synchronous readings')
    p=np.array([s.position_world_m for s in valid])
    y=np.array([s.tmi_total_nt for s in valid])-public_model.main(p)
    sigma=float(settings['sensor_sigma_nt']);common=float(settings.get('unresolved_sigma_nt',0.))
    cov=sigma**2*np.eye(len(valid))+common**2*np.ones((len(valid),len(valid)))
    return MeasurementEpoch(epoch_uid,float(times[0]),tuple(s.sensor_id for s in valid),p,y,cov,
                            np.array([s.orientation_world_xyzw for s in valid]),
                            tuple(s.quality_flags for s in valid))


class SampleClock:
    def __init__(self, sampling_hz: float):
        self.sampling_hz = float(sampling_hz)
        self.next_time_s = 0.0

    def reset(self) -> None:
        self.next_time_s = 0.0

    def consume_if_due(self, simulation_time_s: float) -> bool:
        if simulation_time_s + 1e-12 < self.next_time_s:
            return False
        self.next_time_s += 1.0 / self.sampling_hz
        return True
