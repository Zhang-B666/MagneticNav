"""Deadline-aware continuous SGP planning with a hard safety incumbent."""

from __future__ import annotations

import math
import multiprocessing as mp
import queue
import threading
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError
from dataclasses import dataclass, replace
from time import monotonic
from typing import Deque, Optional

import numpy as np
import tensorflow as tf
from gpflow.config import default_float
from shapely.geometry import LineString, Polygon

from sgptools.methods import ContinuousSGP
from sgptools.utils.gpflow import optimize_model

from .platform import PlanRequest, PlanResult, SafetyReport
from .platform import MissionContext, ModelSnapshot
from .terrain_transform import TerrainAwareIPPTransform
from .trajectory_validator import validate_terrain_path


def _safe_tf_norm(value: tf.Tensor, axis: int) -> tf.Tensor:
    value = tf.convert_to_tensor(value)
    return tf.sqrt(tf.reduce_sum(tf.square(value), axis=axis) + tf.cast(1e-12, value.dtype))


@dataclass(frozen=True)
class ContinuousPlannerSpec:
    adam_learning_rate: float = 0.08
    adam_beta1: float = 0.9
    adam_beta2: float = 0.999
    adam_epsilon: float = 1e-8
    gradient_clip_norm: float = 20.0
    validation_block_steps: int = 5
    # Concurrent mapper/IPC contention makes the former 10% tail too small on
    # the reference Windows CPU.  Reserve 20% for partial-block evaluation,
    # hard validation and result transfer; pilot logs freeze or revise this
    # value before holdout.
    safety_fraction: float = 0.20
    minimum_safety_reserve_s: float = 0.002
    minimum_gradient_window_s: float = 0.05
    objective_improvement_tolerance: float = 1e-9
    elbo_objective_weight: float = 0.20
    posterior_information_weight: float = 0.25
    global_variance_weight: float = 0.45
    global_variance_tail_weight: float = 0.25
    waypoint_separation_weight: float = 1.0
    # Permit only a small numerical tolerance in the sparse conditional-
    # information estimate while preventing material information loss.
    posterior_information_floor_ratio: float = 0.995
    trust_region_lengthscale_ratio: float = 1.0
    far_future_trust_region_lengthscale_ratio: float = 2.0
    vertical_trust_region_lengthscale_ratio: float = 0.10
    future_segment_samples: int = 10
    objective_scale_ema: float = 0.80
    objective_scale_min: float = 1e-6
    objective_scale_max: float = 1e6
    dem_sigma_multiplier: float = 3.0
    navigation_sigma_multiplier: float = 3.0
    energy_objective_weight: float = 0.10
    climb_energy_multiplier: float = 4.0
    safety_guidance_weight: float = 0.25
    risk_clearance_weight: float = 1.0
    kinematic_weight: float = 1.0
    geofence_weight: float = 1.0
    enable_lbfgs_polish: bool = False
    lbfgs_polish_steps: int = 10


def _minimum_turn_radius(xy: np.ndarray) -> float:
    if len(xy) < 3:
        return math.inf
    radii = []
    for first, middle, last in zip(xy[:-2], xy[1:-1], xy[2:]):
        a = float(np.linalg.norm(middle - first))
        b = float(np.linalg.norm(last - middle))
        c = float(np.linalg.norm(last - first))
        twice_area = abs(float(np.cross(middle - first, last - first)))
        if twice_area <= 1e-12:
            radii.append(math.inf)
        else:
            radii.append(a * b * c / (2.0 * twice_area))
    return float(min(radii)) if radii else math.inf


class TerrainSafetyGateway:
    """Independent hard gate applied to every publishable path."""

    def __init__(self, transform: TerrainAwareIPPTransform, spec: ContinuousPlannerSpec):
        self.transform = transform
        self.spec = spec
        self._validation_times: Deque[float] = deque(maxlen=128)
        self._total_validation_time_s = 0.0
        self._last_validation_key = None
        self._last_validation_report: Optional[SafetyReport] = None
        self._cache_lock = threading.Lock()

    @property
    def p99_validation_s(self) -> float:
        if not self._validation_times:
            return 0.0
        return float(np.percentile(np.asarray(self._validation_times), 99))

    def effective_min_clearance(self, request: PlanRequest) -> float:
        mission = request.mission
        return float(
            self.transform.clearance_min
            + self.spec.dem_sigma_multiplier * max(mission.dem_vertical_sigma_m, 0.0)
            + self.spec.navigation_sigma_multiplier * max(mission.navigation_vertical_sigma_m, 0.0)
        )

    def repair(self, path_q: np.ndarray, fixed_count: int, request: PlanRequest) -> np.ndarray:
        q = np.asarray(path_q, dtype=np.float64).reshape(-1, 3).copy()
        fixed_count = int(np.clip(fixed_count, 1, len(q)))
        xmin, xmax, ymin, ymax = self.transform.terrain.bounds
        future = q[fixed_count:]
        if len(future):
            future[:, 0] = np.clip(future[:, 0], xmin, xmax)
            future[:, 1] = np.clip(future[:, 1], ymin, ymax)
            effective = self.effective_min_clearance(request)
            future[:, 2] = np.clip(
                np.maximum(future[:, 2], effective),
                effective,
                self.transform.clearance_max,
            )
            q[fixed_count:] = future
        return q

    @property
    def total_validation_time_s(self) -> float:
        return self._total_validation_time_s

    def validate(
        self,
        path_q: np.ndarray,
        request: PlanRequest,
        *,
        force: bool = False,
    ) -> SafetyReport:
        mission = request.mission
        q = np.asarray(path_q, dtype=np.float64).reshape(-1, 3)
        key = (
            q.shape, q.tobytes(), mission.mission_polygon_enu_m.tobytes(),
            tuple(polygon.tobytes() for polygon in mission.no_fly_polygons_enu_m),
            mission.energy_remaining_j, mission.reserve_energy_j,
            mission.joules_per_meter, mission.joules_per_meter_climb,
            mission.cruise_speed_mps, mission.max_vertical_speed_mps,
            mission.min_turn_radius_m, mission.max_segment_length_m,
            mission.dem_vertical_sigma_m,
            mission.navigation_vertical_sigma_m, mission.dem_timestamp_s,
            mission.current_time_s, mission.max_dem_age_s, mission.dem_valid,
        )
        with self._cache_lock:
            if (
                not force
                and key == self._last_validation_key
                and self._last_validation_report is not None
            ):
                return self._last_validation_report
        start = monotonic()
        validation = validate_terrain_path(path_q, self.transform)
        _, world = self.transform.flight_path(q, samples_per_segment=120)
        vectors = np.diff(world, axis=0)
        segment_length = np.linalg.norm(vectors, axis=1)
        waypoint_world = self.transform.to_world(q)
        waypoint_segment_length = np.linalg.norm(np.diff(waypoint_world, axis=0), axis=1)
        horizontal = np.linalg.norm(vectors[:, :2], axis=1)
        segment_time = horizontal / max(mission.cruise_speed_mps, 1e-9)
        vertical_speed = np.abs(vectors[:, 2]) / np.maximum(segment_time, 1e-9)
        max_vertical_speed = float(np.max(vertical_speed)) if len(vertical_speed) else 0.0
        min_turn_radius = _minimum_turn_radius(q[:, :2])
        positive_climb = float(np.maximum(vectors[:, 2], 0.0).sum())
        path_length = float(segment_length.sum())
        home = mission.return_home_enu_m[:2]
        return_distance = float(np.linalg.norm(q[-1, :2] - home))
        predicted_energy = (
            (path_length + return_distance) * mission.joules_per_meter
            + positive_climb * mission.joules_per_meter_climb
        )
        violations = list(validation.violations)
        warnings = list(validation.warnings)
        effective_clearance = self.effective_min_clearance(request)
        if validation.min_clearance < effective_clearance - 1e-6:
            violations.append("risk_adjusted_clearance")
        if max_vertical_speed > mission.max_vertical_speed_mps + 1e-6:
            violations.append("vertical_speed")
        if min_turn_radius < mission.min_turn_radius_m - 1e-6:
            violations.append("turn_radius")
        if (
            len(waypoint_segment_length)
            and float(np.max(waypoint_segment_length)) > mission.max_segment_length_m + 1e-6
        ):
            violations.append("anomalous_jump")
        if predicted_energy > mission.energy_remaining_j - mission.reserve_energy_j + 1e-6:
            violations.append("energy_reserve")
        if not mission.dem_is_fresh:
            violations.append("dem_missing_or_stale")
        line = LineString(q[:, :2])
        mission_polygon = Polygon(mission.mission_polygon_enu_m)
        if not mission_polygon.covers(line):
            violations.append("mission_geofence")
        for no_fly in mission.no_fly_polygons_enu_m:
            if line.intersects(Polygon(no_fly)):
                violations.append("no_fly_zone")
                break
        elapsed = monotonic() - start
        self._validation_times.append(elapsed)
        self._total_validation_time_s += elapsed
        report = SafetyReport(
            safe=not violations,
            violations=tuple(dict.fromkeys(violations)),
            warnings=tuple(dict.fromkeys(warnings)),
            min_clearance_m=validation.min_clearance,
            max_climb_angle_deg=validation.max_climb_angle_deg,
            max_vertical_speed_mps=max_vertical_speed,
            min_turn_radius_m=min_turn_radius,
            path_length_m=path_length,
            predicted_energy_j=predicted_energy,
            effective_min_clearance_m=effective_clearance,
        )
        with self._cache_lock:
            self._last_validation_key = key
            self._last_validation_report = report
        return report


class AnytimeContinuousSGP:
    """Jointly optimize future SGP inducing locations until a wall-clock cut-off.

    The underlying :class:`ContinuousSGP` ELBO remains the information
    objective.  Adam is implemented explicitly so its state survives small,
    interruptible blocks and only the inducing-location tensor is updated.
    """

    def __init__(
        self,
        method: ContinuousSGP,
        transform: TerrainAwareIPPTransform,
        spec: ContinuousPlannerSpec = ContinuousPlannerSpec(),
    ):
        self.method = method
        self.transform = transform
        self.spec = spec
        self.safety_gateway = TerrainSafetyGateway(transform, spec)
        shape = tuple(int(value) for value in method.sgpr.inducing_variable.Z.shape)
        dtype = default_float()
        self._adam_m = tf.Variable(tf.zeros(shape, dtype=dtype), trainable=False)
        self._adam_v = tf.Variable(tf.zeros(shape, dtype=dtype), trainable=False)
        self._adam_step = tf.Variable(0, dtype=tf.int64, trainable=False)
        self._step_times: Deque[float] = deque(maxlen=128)
        self._setup_times: Deque[float] = deque(maxlen=128)
        self._total_gradient_time_s = 0.0
        self._accepted_model_version = -1
        self._accepted_fixed_count: Optional[int] = None
        self._active_request: Optional[PlanRequest] = None
        self._posterior_information_state = None
        self._posterior_local_states = []
        self._global_current_variance = None
        objective_data = np.asarray(method.sgpr.data[0], dtype=np.float64).reshape(-1, 3)
        self._global_objective_world = tf.constant(objective_data, dtype=default_float())
        self._optimization_origin: Optional[np.ndarray] = None
        self._trust_region_xy_radius: Optional[np.ndarray] = None
        self._trust_region_z_radius: Optional[np.ndarray] = None
        self._gradient_coordinate_scale = np.ones(3, dtype=np.float64)
        self._objective_baselines = {
            name: 0.0 for name in ("elbo", "information", "variance", "energy", "safety")
        }
        self._objective_gradient_scales = {
            name: 1.0 for name in self._objective_baselines
        }
        self._objective_scale_ema_state = {}
        self._normalization_fixed_count: Optional[int] = None
        self._lock = threading.RLock()

    @property
    def accepted_model_version(self) -> int:
        return self._accepted_model_version

    @property
    def p99_gradient_step_s(self) -> float:
        if not self._step_times:
            return 0.0
        return float(np.percentile(np.asarray(self._step_times), 99))

    @property
    def p99_setup_s(self) -> float:
        if not self._setup_times:
            return 0.0
        return float(np.percentile(np.asarray(self._setup_times), 99))

    def accept_model_snapshot(self, request: PlanRequest) -> bool:
        """Install a causal posterior snapshot; future labels never enter planning."""
        if (
            self._accepted_model_version == request.model_snapshot.version
            and self._accepted_fixed_count == int(request.fixed_count)
        ):
            return False
        parameters = request.model_snapshot.kernel_parameters
        kernel = self.method.sgpr.kernel
        kernel_name = str(parameters.get("kernel", "rbf"))
        if hasattr(kernel, "kernels") and kernel_name == "multiscale":
            children = tuple(kernel.kernels)
            if len(children) >= 2:
                xy = float(parameters.get("lengthscale_xy", 1.0))
                z = float(parameters.get("lengthscale_z", xy))
                variance = float(parameters.get("kernel_variance", 1.0))
                children[0].lengthscales.assign([xy, xy, z])
                children[0].variance.assign(0.60 * variance)
                children[1].lengthscales.assign([4.0 * xy, 4.0 * xy, z])
                children[1].variance.assign(0.40 * variance)
        elif hasattr(kernel, "lengthscales"):
            current = np.asarray(kernel.lengthscales.numpy(), dtype=np.float64)
            xy = float(parameters.get("lengthscale_xy", current.reshape(-1)[0]))
            z = float(parameters.get("lengthscale_z", current.reshape(-1)[-1]))
            target = np.array([xy, xy, z]) if current.size == 3 else np.full_like(current, xy)
            kernel.lengthscales.assign(target.reshape(current.shape))
        if hasattr(kernel, "variance") and "kernel_variance" in parameters:
            kernel.variance.assign(float(parameters["kernel_variance"]))
        if "noise_variance" in parameters:
            self.method.sgpr.likelihood.variance.assign(float(parameters["noise_variance"]))
        xy = max(float(parameters.get("lengthscale_xy", 1.0)), 1e-9)
        z = max(float(parameters.get("lengthscale_z", xy)), 1e-9)
        self._gradient_coordinate_scale = np.array([xy, xy, z], dtype=np.float64)
        count = len(request.current_path_q)
        fixed = int(request.fixed_count)
        remaining = max(count - fixed, 0)
        xy_radii = np.zeros(count, dtype=np.float64)
        if remaining:
            near = max(float(self.spec.trust_region_lengthscale_ratio), 0.0)
            far = max(float(self.spec.far_future_trust_region_lengthscale_ratio), near)
            ratios = np.linspace(near, far, remaining, dtype=np.float64)
            xy_radii[fixed:] = xy * ratios
        self._trust_region_xy_radius = xy_radii
        z_radii = np.zeros(count, dtype=np.float64)
        z_radii[fixed:] = z * max(
            float(self.spec.vertical_trust_region_lengthscale_ratio), 0.0
        )
        self._trust_region_z_radius = z_radii
        self._posterior_information_state = self._prepare_posterior_information_state(
            request.model_snapshot.posterior_states.get("global")
        )
        self._posterior_local_states = []
        for tile_id in request.model_snapshot.active_tile_ids:
            prepared = self._prepare_posterior_information_state(
                request.model_snapshot.posterior_states.get(tile_id)
            )
            if prepared is not None and "blend_center_xy" in prepared:
                self._posterior_local_states.append(prepared)
        # K(X,X) and its diagonal depend on the immutable map snapshot and the
        # fixed evaluation grid, never on the candidate route.  Cache this
        # once per accepted snapshot instead of rebuilding it in every
        # objective and gradient evaluation.
        self._global_current_variance = None
        if (
            self._posterior_information_state is not None
            and int(self._global_objective_world.shape[0]) > 0
        ):
            objective = tf.cast(self._global_objective_world, default_float())
            covariance_xx = self._posterior_covariance(objective, objective)
            self._global_current_variance = tf.stop_gradient(
                tf.maximum(tf.linalg.diag_part(covariance_xx), 0.0)
            )
        self._accepted_model_version = request.model_snapshot.version
        self._accepted_fixed_count = int(request.fixed_count)
        return True

    @staticmethod
    def _prepare_posterior_information_state(state):
        """Convert the immutable sparse posterior into TensorFlow constants.

        The online mapper stores a Gaussian posterior over whitened Nystrom
        feature weights.  Reusing that covariance here makes the planning
        objective conditional on all observations represented by the snapshot,
        without exposing measurements or simulator truth to the planner.
        """
        if not state:
            return None
        try:
            spec = dict(state["spec"])
            centers = np.asarray(state["centers"], dtype=np.float64)
            Lzz = np.asarray(state["Lzz"], dtype=np.float64)
            chol_precision = np.asarray(state["chol_precision"], dtype=np.float64)
            if (
                centers.ndim != 2
                or centers.shape[1] != 3
                or Lzz.shape != (len(centers), len(centers))
                or chol_precision.ndim != 2
                or chol_precision.shape[0] != chol_precision.shape[1]
            ):
                return None
            dtype = default_float()
            prepared = {
                "centers": tf.constant(centers, dtype=dtype),
                "Lzz": tf.constant(Lzz, dtype=dtype),
                "chol_precision": tf.constant(chol_precision, dtype=dtype),
                "lengthscales": tf.constant(
                    [float(spec["lengthscale_xy"]), float(spec["lengthscale_xy"]),
                     float(spec["lengthscale_z"])], dtype=dtype
                ),
                "kernel_variance": tf.constant(float(spec.get("kernel_variance", 1.0)), dtype=dtype),
                "noise_variance": tf.constant(max(float(state["noise_variance"]), 1e-8), dtype=dtype),
                "linear_mean": bool(spec.get("linear_mean", False)),
                "kernel": str(spec.get("kernel", "rbf")),
            }
            if "blend_center_xy" in state and "blend_half_size" in state:
                prepared["blend_center_xy"] = tf.constant(
                    np.asarray(state["blend_center_xy"], dtype=np.float64), dtype=dtype
                )
                prepared["blend_half_size"] = tf.constant(
                    max(float(state["blend_half_size"]), 1e-9), dtype=dtype
                )
            return prepared
        except (KeyError, TypeError, ValueError):
            return None

    @staticmethod
    def _posterior_kernel(left: tf.Tensor, right: tf.Tensor, state) -> tf.Tensor:
        dtype = left.dtype
        lengths = tf.cast(state["lengthscales"], dtype)
        variance = tf.cast(state["kernel_variance"], dtype)
        scaled = (left[:, None, :] - tf.cast(right, dtype)[None, :, :]) / lengths[None, None, :]
        r2 = tf.reduce_sum(tf.square(scaled), axis=2)
        if state.get("kernel") == "multiscale":
            return variance * (
                tf.cast(0.60, dtype) * tf.exp(-0.5 * r2)
                + tf.cast(0.40, dtype) * tf.exp(-0.5 * r2 / tf.cast(16.0, dtype))
            )
        return variance * tf.exp(-0.5 * r2)

    def _posterior_information(
        self,
        world: tf.Tensor,
        covariance: Optional[tf.Tensor] = None,
    ) -> tf.Tensor:
        """Conditional mutual information of prospective sensor samples.

        For posterior feature covariance ``Precision^-1`` this evaluates
        ``0.5 log|I + B'B/noise|`` with ``B = Phi Precision^-1/2``.  Dividing
        by feature count keeps its scale stable as tile budgets change.
        """
        state = self._posterior_information_state
        if state is None or self.spec.posterior_information_weight <= 0.0:
            return tf.cast(0.0, world.dtype)
        if covariance is None:
            covariance = self._posterior_covariance(world, world)
        covariance = 0.5 * (covariance + tf.transpose(covariance))
        point_count = tf.shape(world)[0]
        gram = tf.eye(point_count, dtype=world.dtype) + (
            covariance / tf.cast(state["noise_variance"], world.dtype)
        )
        gram += tf.cast(1e-8, world.dtype) * tf.eye(point_count, dtype=world.dtype)
        chol = tf.linalg.cholesky(gram)
        information = tf.reduce_sum(tf.math.log(tf.linalg.diag_part(chol)))
        return information / tf.cast(tf.maximum(point_count, 1), world.dtype)

    def _single_posterior_covariance(
        self, left: tf.Tensor, right: tf.Tensor, state
    ) -> tf.Tensor:
        dtype = left.dtype
        right = tf.cast(right, dtype)
        centers = tf.cast(state["centers"], dtype)

        def features(points: tf.Tensor):
            kernel_xz = self._posterior_kernel(points, centers, state)
            base = tf.transpose(tf.linalg.triangular_solve(
                tf.cast(state["Lzz"], dtype), tf.transpose(kernel_xz), lower=True
            ))
            full = base
            if state["linear_mean"]:
                linear = tf.concat(
                    (tf.ones((tf.shape(points)[0], 1), dtype=dtype), points), axis=1
                )
                full = tf.concat((base, tf.cast(0.35, dtype) * linear), axis=1)
            whitened = tf.transpose(tf.linalg.triangular_solve(
                tf.cast(state["chol_precision"], dtype), tf.transpose(full), lower=True
            ))
            return base, whitened

        base_left, white_left = features(tf.cast(left, dtype))
        base_right, white_right = features(right)
        prior = self._posterior_kernel(left, right, state)
        covariance = (
            prior
            - tf.matmul(base_left, base_right, transpose_b=True)
            + tf.matmul(white_left, white_right, transpose_b=True)
        )
        return covariance

    @staticmethod
    def _local_blend_weights(points: tf.Tensor, states) -> tf.Tensor:
        if not states:
            return tf.zeros((tf.shape(points)[0], 0), dtype=points.dtype)
        raw = []
        for state in states:
            center = tf.cast(state["blend_center_xy"], points.dtype)
            half = tf.cast(state["blend_half_size"], points.dtype)
            normalized = tf.abs(points[:, :2] - center[None, :]) / half
            raw.append(tf.nn.relu(1.0 - tf.reduce_max(normalized, axis=1)))
        stacked = tf.stack(raw, axis=1)
        total = tf.reduce_sum(stacked, axis=1, keepdims=True)
        return tf.where(total > 0.0, stacked / tf.maximum(total, 1e-12), stacked)

    def _posterior_covariance(self, left: tf.Tensor, right: tf.Tensor) -> tf.Tensor:
        """Global plus tile-blended covariance used by planning and mapping."""
        state = self._posterior_information_state
        if state is None:
            return tf.zeros((tf.shape(left)[0], tf.shape(right)[0]), dtype=left.dtype)
        covariance = self._single_posterior_covariance(left, right, state)
        if not self._posterior_local_states:
            return covariance
        left_weights = self._local_blend_weights(left, self._posterior_local_states)
        right_weights = self._local_blend_weights(right, self._posterior_local_states)
        for index, local_state in enumerate(self._posterior_local_states):
            local = self._single_posterior_covariance(left, right, local_state)
            covariance += (
                left_weights[:, index:index + 1]
                * tf.transpose(right_weights[:, index:index + 1])
                * local
            )
        return covariance

    def _global_posterior_variance(
        self,
        route_world: tf.Tensor,
        covariance_zz: Optional[tf.Tensor] = None,
    ) -> tf.Tensor:
        """Integrated full-domain variance after hypothetical route samples.

        GP conditional covariance depends on sample locations but not their
        unseen labels, so this objective remains causal and truth-free.
        """
        state = self._posterior_information_state
        if (
            state is None
            or self.spec.global_variance_weight <= 0.0
            or int(self._global_objective_world.shape[0]) == 0
        ):
            return tf.cast(0.0, route_world.dtype)
        objective = tf.cast(self._global_objective_world, route_world.dtype)
        route = tf.cast(route_world, route_world.dtype)
        current_variance = self._global_current_variance
        if current_variance is None:
            covariance_xx = self._posterior_covariance(objective, objective)
            current_variance = tf.maximum(tf.linalg.diag_part(covariance_xx), 0.0)
        else:
            current_variance = tf.cast(current_variance, route_world.dtype)
        covariance_xz = self._posterior_covariance(objective, route)
        if covariance_zz is None:
            covariance_zz = self._posterior_covariance(route, route)
        count = tf.shape(route)[0]
        noise = tf.cast(state["noise_variance"], route_world.dtype)
        system = 0.5 * (covariance_zz + tf.transpose(covariance_zz))
        system += (noise + tf.cast(1e-8, route_world.dtype)) * tf.eye(count, dtype=route_world.dtype)
        solved = tf.linalg.cholesky_solve(tf.linalg.cholesky(system), tf.transpose(covariance_xz))
        reduction = tf.reduce_sum(covariance_xz * tf.transpose(solved), axis=1)
        remaining = tf.maximum(current_variance - reduction, 0.0)
        mean_variance = tf.reduce_mean(remaining)
        objective_count = int(self._global_objective_world.shape[0])
        tail_count = max(1, int(math.ceil(0.10 * objective_count)))
        tail_variance = tf.reduce_mean(tf.math.top_k(remaining, k=tail_count).values)
        return mean_variance + tf.cast(
            self.spec.global_variance_tail_weight, route_world.dtype
        ) * tail_variance

    def _future_route_world(self, q: tf.Tensor, fixed_count: int) -> tf.Tensor:
        """Differentiable samples along every still-actionable flight segment."""
        start = max(int(fixed_count) - 1, 0)
        future_q = q[start:]
        dense_q = self.transform._interpolate(
            future_q, max(int(self.spec.future_segment_samples), 2)
        )
        _, dense_world = self.transform._slope_safe_world_tf(dense_q)
        return dense_world

    def _objective_components(self):
        """Return dimensionless minimization components before gradient balancing."""
        z = self.method.sgpr.inducing_variable.Z
        elbo = self.method.sgpr.elbo()
        q = self.transform._full_q(z)
        _, world = self.transform.flight_path_tf(z)
        vectors = world[1:] - world[:-1]
        distance = tf.reduce_sum(_safe_tf_norm(vectors, axis=1))
        climb = tf.reduce_sum(tf.nn.relu(vectors[:, 2]))
        energy = distance + tf.cast(self.spec.climb_energy_multiplier, world.dtype) * climb
        fixed_count = 1 if self._active_request is None else self._active_request.fixed_count
        prospective_world = self._future_route_world(q, fixed_count)
        prospective_covariance = None
        if (
            self._posterior_information_state is not None
            and (
                self.spec.posterior_information_weight > 0.0
                or self.spec.global_variance_weight > 0.0
            )
        ):
            prospective_covariance = self._posterior_covariance(
                prospective_world, prospective_world
            )
        posterior_information = self._posterior_information(
            prospective_world, prospective_covariance
        )
        global_variance = self._global_posterior_variance(
            prospective_world, prospective_covariance
        )
        objective_count = max(int(self._global_objective_world.shape[0]), 1)
        elbo_loss = -elbo / tf.cast(objective_count, world.dtype)
        prior_variance = 1.0
        if self._posterior_information_state is not None:
            prior_variance = max(
                float(self._posterior_information_state["kernel_variance"].numpy()), 1e-9
            )
        variance_loss = global_variance / tf.cast(prior_variance, world.dtype)
        xmin, xmax, ymin, ymax = self.transform.terrain.bounds
        map_diagonal = max(math.hypot(xmax - xmin, ymax - ymin), 1e-9)
        energy_loss = energy / tf.cast(map_diagonal, world.dtype)
        safety_terms = []
        request = self._active_request
        if request is not None:
            mission = request.mission
            effective = tf.cast(self.safety_gateway.effective_min_clearance(request), world.dtype)
            safety_terms.append(
                tf.cast(self.spec.risk_clearance_weight, world.dtype) * tf.reduce_mean(
                    tf.square(tf.nn.relu(effective - q[:, 2]) / tf.maximum(effective, 1e-9))
                )
            )
            if np.isfinite(mission.max_vertical_speed_mps):
                horizontal = _safe_tf_norm(vectors[:, :2], axis=1)
                segment_time = horizontal / tf.cast(max(mission.cruise_speed_mps, 1e-9), world.dtype)
                vertical_speed = tf.abs(vectors[:, 2]) / tf.maximum(segment_time, tf.cast(1e-9, world.dtype))
                excess = tf.nn.relu(vertical_speed - tf.cast(mission.max_vertical_speed_mps, world.dtype))
                speed_scale = tf.cast(max(mission.max_vertical_speed_mps, 1e-9), world.dtype)
                safety_terms.append(
                    tf.cast(self.spec.kinematic_weight, world.dtype)
                    * tf.reduce_mean(tf.square(excess / speed_scale))
                )
            if mission.min_turn_radius_m > 0.0:
                first = q[:-2, :2]
                middle = q[1:-1, :2]
                last = q[2:, :2]
                a = _safe_tf_norm(middle - first, axis=1)
                b = _safe_tf_norm(last - middle, axis=1)
                c = _safe_tf_norm(last - first, axis=1)
                twice_area = tf.abs(
                    (middle[:, 0] - first[:, 0]) * (last[:, 1] - first[:, 1])
                    - (middle[:, 1] - first[:, 1]) * (last[:, 0] - first[:, 0])
                )
                radius = a * b * c / tf.maximum(2.0 * twice_area, tf.cast(1e-9, world.dtype))
                turn_excess = tf.nn.relu(tf.cast(mission.min_turn_radius_m, world.dtype) - radius)
                turn_scale = tf.cast(max(mission.min_turn_radius_m, 1e-9), world.dtype)
                safety_terms.append(
                    tf.cast(self.spec.kinematic_weight, world.dtype)
                    * tf.reduce_mean(tf.square(turn_excess / turn_scale))
                )
            buffer = max(mission.min_turn_radius_m, self.transform.min_waypoint_separation, 1e-3)
            mission_signed = self._signed_polygon_distance_tf(q[:, :2], mission.mission_polygon_enu_m, inside_positive=True)
            buffer_tf = tf.cast(buffer, world.dtype)
            safety_terms.append(
                tf.cast(self.spec.geofence_weight, world.dtype) * tf.reduce_mean(
                    tf.square(tf.nn.relu(buffer_tf - mission_signed) / buffer_tf)
                )
            )
            for polygon in mission.no_fly_polygons_enu_m:
                safe_signed = self._signed_polygon_distance_tf(q[:, :2], polygon, inside_positive=False)
                safety_terms.append(
                    tf.cast(self.spec.geofence_weight, world.dtype) * tf.reduce_mean(
                        tf.square(tf.nn.relu(buffer_tf - safe_signed) / buffer_tf)
                    )
                )
        pairwise = _safe_tf_norm(q[:, None, :2] - q[None, :, :2], axis=2)
        upper = tf.linalg.band_part(tf.ones_like(pairwise, dtype=tf.bool), 0, -1)
        diagonal = tf.eye(tf.shape(q)[0], dtype=tf.bool)
        mask = tf.logical_and(upper, tf.logical_not(diagonal))
        distances = tf.boolean_mask(pairwise, mask)
        separation = tf.nn.relu(
            tf.cast(self.transform.min_waypoint_separation, world.dtype) - distances
        )
        separation_scale = tf.cast(
            max(self.transform.min_waypoint_separation, 1e-9), world.dtype
        )
        safety_terms.append(
            tf.cast(self.spec.waypoint_separation_weight, world.dtype)
            * tf.reduce_mean(tf.square(separation / separation_scale))
        )
        safety_loss = (
            tf.add_n(safety_terms) / tf.cast(len(safety_terms), world.dtype)
            if safety_terms else tf.cast(0.0, world.dtype)
        )
        return {
            "elbo": elbo_loss,
            "information": -posterior_information,
            "variance": variance_loss,
            "energy": energy_loss,
            "safety": safety_loss,
        }

    def _refresh_objective_scales(self, fixed_count: int) -> None:
        """Freeze per-cycle baselines and EMA-smoothed gradient RMS scales."""
        variable = self.method.sgpr.inducing_variable.Z
        source = variable.unconstrained_variable
        with tf.GradientTape(persistent=True) as tape:
            components = self._objective_components()
        mask = np.ones(tuple(int(value) for value in variable.shape), dtype=np.float64)
        mask[:fixed_count] = 0.0
        mask_tf = tf.constant(mask, dtype=source.dtype)
        ema = float(np.clip(self.spec.objective_scale_ema, 0.0, 0.9999))
        lower = max(float(self.spec.objective_scale_min), 1e-12)
        upper = max(float(self.spec.objective_scale_max), lower)
        for name, component in components.items():
            self._objective_baselines[name] = float(component.numpy())
            gradient = tape.gradient(component, source)
            if gradient is None:
                measured = 1.0
            else:
                future_gradient = gradient * mask_tf
                measured = float(tf.sqrt(tf.reduce_mean(tf.square(future_gradient))).numpy())
                if not np.isfinite(measured) or measured < lower:
                    measured = 1.0
            previous = self._objective_scale_ema_state.get(name, measured)
            smoothed = ema * previous + (1.0 - ema) * measured
            smoothed = float(np.clip(smoothed, lower, upper))
            self._objective_scale_ema_state[name] = smoothed
            self._objective_gradient_scales[name] = smoothed
        del tape
        self._normalization_fixed_count = int(fixed_count)

    def _refresh_objective_baselines(self) -> None:
        """Rebase component origins while keeping the cycle's scales frozen."""
        for name, component in self._objective_components().items():
            self._objective_baselines[name] = float(component.numpy())

    def _objective(self) -> tf.Tensor:
        components = self._objective_components()
        dtype = next(iter(components.values())).dtype
        weights = {
            "elbo": self.spec.elbo_objective_weight,
            "information": self.spec.posterior_information_weight,
            "variance": self.spec.global_variance_weight,
            "energy": self.spec.energy_objective_weight,
            "safety": self.spec.safety_guidance_weight,
        }
        normalized = []
        for name, component in components.items():
            baseline = tf.cast(self._objective_baselines.get(name, 0.0), dtype)
            scale = tf.cast(max(self._objective_gradient_scales.get(name, 1.0), 1e-12), dtype)
            normalized.append(
                tf.cast(weights[name], dtype) * (component - baseline) / scale
            )
        return tf.add_n(normalized)

    def _posterior_information_value(self) -> float:
        z = self.method.sgpr.inducing_variable.Z
        q = self.transform._full_q(z)
        value = float(self._posterior_information(self.transform.to_world_tf(q)).numpy())
        return value if np.isfinite(value) else -math.inf

    @staticmethod
    def _signed_polygon_distance_tf(points: tf.Tensor, polygon: np.ndarray, inside_positive: bool) -> tf.Tensor:
        """Piecewise-differentiable signed distance to a simple polygon."""
        dtype = points.dtype
        vertices = tf.constant(np.asarray(polygon, dtype=np.float64), dtype=dtype)
        first = vertices
        second = tf.roll(vertices, shift=-1, axis=0)
        segment = second - first
        relative = points[:, None, :] - first[None, :, :]
        projection = tf.reduce_sum(relative * segment[None, :, :], axis=2) / tf.maximum(
            tf.reduce_sum(tf.square(segment), axis=1)[None, :], tf.cast(1e-12, dtype)
        )
        projection = tf.clip_by_value(projection, 0.0, 1.0)
        closest = first[None, :, :] + projection[:, :, None] * segment[None, :, :]
        distance = tf.reduce_min(_safe_tf_norm(points[:, None, :] - closest, axis=2), axis=1)

        px = points[:, 0, None]
        py = points[:, 1, None]
        x1, y1 = first[:, 0][None, :], first[:, 1][None, :]
        x2, y2 = second[:, 0][None, :], second[:, 1][None, :]
        crossing = tf.logical_and(
            tf.not_equal(y1 > py, y2 > py),
            px < (x2 - x1) * (py - y1) / (y2 - y1 + tf.cast(1e-12, dtype)) + x1,
        )
        inside = tf.math.floormod(tf.reduce_sum(tf.cast(crossing, tf.int32), axis=1), 2) == 1
        signed_inside = tf.where(inside, distance, -distance)
        return signed_inside if inside_positive else -signed_inside

    def _loss_value(self) -> float:
        value = float(self._objective().numpy())
        return value if np.isfinite(value) else math.inf

    def _gradient_step(self, fixed_count: int, fixed_prefix: np.ndarray) -> bool:
        start = monotonic()
        variable = self.method.sgpr.inducing_variable.Z
        source = variable.unconstrained_variable
        with tf.GradientTape() as tape:
            loss = self._objective()
        gradient = tape.gradient(loss, source)
        if gradient is None or not bool(tf.reduce_all(tf.math.is_finite(gradient)).numpy()):
            return False
        mask = np.ones(tuple(int(value) for value in variable.shape), dtype=np.float64)
        mask[:fixed_count] = 0.0
        gradient = gradient * tf.constant(mask, dtype=gradient.dtype)
        gradient, _ = tf.clip_by_global_norm([gradient], self.spec.gradient_clip_norm)
        gradient = gradient[0]
        beta1 = tf.cast(self.spec.adam_beta1, gradient.dtype)
        beta2 = tf.cast(self.spec.adam_beta2, gradient.dtype)
        self._adam_step.assign_add(1)
        self._adam_m.assign(beta1 * self._adam_m + (1.0 - beta1) * gradient)
        self._adam_v.assign(beta2 * self._adam_v + (1.0 - beta2) * tf.square(gradient))
        step_float = tf.cast(self._adam_step, gradient.dtype)
        m_hat = self._adam_m / (1.0 - tf.pow(beta1, step_float))
        v_hat = self._adam_v / (1.0 - tf.pow(beta2, step_float))
        # Adam operates in kernel-lengthscale-normalized coordinates.  The
        # production 0.08 rate is about 0.8 m per step when ell_xy=10 m.
        coordinate_scale = tf.constant(
            self._gradient_coordinate_scale.reshape(1, -1), dtype=gradient.dtype
        )
        proposal = source - (
            tf.cast(self.spec.adam_learning_rate, gradient.dtype)
            * coordinate_scale
            * m_hat
            / (tf.sqrt(v_hat) + tf.cast(self.spec.adam_epsilon, gradient.dtype))
        )
        proposal_np = np.asarray(proposal.numpy(), dtype=np.float64)
        xmin, xmax, ymin, ymax = self.transform.terrain.bounds
        proposal_np[:, 0] = np.clip(proposal_np[:, 0], xmin, xmax)
        proposal_np[:, 1] = np.clip(proposal_np[:, 1], ymin, ymax)
        proposal_np[:, 2] = np.clip(
            proposal_np[:, 2], self.transform.clearance_min, self.transform.clearance_max
        )
        if self._optimization_origin is not None and self._trust_region_xy_radius is not None:
            delta = proposal_np - self._optimization_origin
            radius_xy = self._trust_region_xy_radius
            xy_norm = np.linalg.norm(delta[:, :2], axis=1)
            xy_scale = np.minimum(1.0, radius_xy / np.maximum(xy_norm, 1e-12))
            delta[:, :2] *= xy_scale[:, None]
            if self._trust_region_z_radius is not None:
                radius_z = self._trust_region_z_radius
                delta[:, 2] = np.clip(delta[:, 2], -radius_z, radius_z)
            proposal_np = self._optimization_origin + delta
        proposal_np[:fixed_count] = fixed_prefix
        variable.assign(proposal_np)
        elapsed = monotonic() - start
        self._step_times.append(elapsed)
        self._total_gradient_time_s += elapsed
        return True

    def fallback_result(self, request: PlanRequest, reason: str, elapsed_s: float = 0.0) -> PlanResult:
        path = self.safety_gateway.repair(request.incumbent_path_q, request.fixed_count, request)
        safety = self.safety_gateway.validate(path, request)
        return PlanResult(
            request_id=request.request_id, path_q=path,
            objective=math.inf, initial_objective=math.inf, gradient_steps=0,
            model_version=request.model_snapshot.version, elapsed_s=elapsed_s,
            deadline_monotonic_s=request.mission.hard_deadline_monotonic_s,
            deadline_met=monotonic() <= request.mission.hard_deadline_monotonic_s,
            improved=False, stop_reason=reason, safety=safety,
        )

    def publication_deadline(self, request: PlanRequest, extra_reserve_s: float = 0.0) -> float:
        """Return the control-side cut-off, leaving validation/IPC reserve."""
        now = monotonic()
        hard = request.mission.hard_deadline_monotonic_s
        total_budget = max(hard - now, 0.0)
        reserve = max(
            self.spec.minimum_safety_reserve_s,
            total_budget * self.spec.safety_fraction,
            self.safety_gateway.p99_validation_s + float(extra_reserve_s),
        )
        return max(now, hard - reserve)

    def has_gradient_window(self, request: PlanRequest, extra_reserve_s: float = 0.0) -> bool:
        available = self.publication_deadline(request, extra_reserve_s) - monotonic()
        required = self.p99_setup_s + max(
            self.spec.minimum_gradient_window_s,
            self.p99_gradient_step_s,
        )
        return available >= required

    def warmup(self, request: PlanRequest) -> bool:
        """Compile once, then retain only steady-state planning timings.

        TensorFlow's first eager gradient evaluation includes one-off tracing and
        kernel initialization.  Treating that cold-start latency as the p99 cost
        of every later gradient can make a correctly pre-warmed CPU planner
        reject every mission cycle as ``insufficient_gradient_window``.  The
        second pass is representative of the process that will execute plans.
        """
        with self._lock:
            valid = False
            for pass_index in range(2):
                if pass_index == 1:
                    self._setup_times.clear()
                    self._step_times.clear()
                    self.safety_gateway._validation_times.clear()
                    self.safety_gateway._last_validation_key = None
                    self.safety_gateway._last_validation_report = None
                setup_start = monotonic()
                self.accept_model_snapshot(request)
                self._active_request = request
                initial = self.safety_gateway.repair(
                    request.incumbent_path_q, request.fixed_count, request
                )
                if not self.safety_gateway.validate(initial, request).safe:
                    return False
                self.transform.update_Xu_fixed(initial[: request.fixed_count])
                variable = self.method.sgpr.inducing_variable.Z
                variable.assign(initial)
                self._optimization_origin = initial.copy()
                self._refresh_objective_scales(request.fixed_count)
                self._setup_times.append(monotonic() - setup_start)
                source = variable.unconstrained_variable
                gradient_start = monotonic()
                with tf.GradientTape() as tape:
                    loss = self._objective()
                gradient = tape.gradient(loss, source)
                gradient_elapsed = monotonic() - gradient_start
                self._step_times.append(gradient_elapsed)
                self._total_gradient_time_s += gradient_elapsed
                valid = (
                    gradient is not None
                    and bool(tf.reduce_all(tf.math.is_finite(gradient)).numpy())
                    and np.isfinite(float(loss.numpy()))
                )
                variable.assign(initial)
                self._adam_m.assign(tf.zeros_like(self._adam_m))
                self._adam_v.assign(tf.zeros_like(self._adam_v))
                self._adam_step.assign(0)
                if not valid:
                    return False
            return bool(valid)

    def optimize(self, request: PlanRequest) -> PlanResult:
        start = monotonic()
        with self._lock:
            gradient_time_before = self._total_gradient_time_s
            validation_time_before = self.safety_gateway.total_validation_time_s
            self.accept_model_snapshot(request)
            self._active_request = request
            deadline = request.mission.hard_deadline_monotonic_s
            total_budget = max(deadline - start, 0.0)
            reserve = max(
                self.spec.minimum_safety_reserve_s,
                total_budget * self.spec.safety_fraction,
                self.safety_gateway.p99_validation_s,
            )
            compute_deadline = deadline - reserve
            gradient_budget_s = max(compute_deadline - start, 0.0)
            initial = self.safety_gateway.repair(
                request.incumbent_path_q, request.fixed_count, request
            )
            self._optimization_origin = initial.copy()
            initial_safety = self.safety_gateway.validate(initial, request)
            if not initial_safety.safe:
                return self.fallback_result(request, "unsafe_initial_incumbent", monotonic() - start)
            self.transform.update_Xu_fixed(initial[: request.fixed_count])
            variable = self.method.sgpr.inducing_variable.Z
            variable.assign(initial)
            if self._normalization_fixed_count != request.fixed_count:
                self._refresh_objective_scales(request.fixed_count)
            else:
                self._refresh_objective_baselines()
            initial_objective = self._loss_value()
            initial_information = self._posterior_information_value()
            self._setup_times.append(monotonic() - start)
            best_path = initial.copy()
            best_objective = initial_objective
            best_information = initial_information
            best_safety = initial_safety
            steps = 0
            accepted_steps = 0
            stop_reason = "deadline" if request.optimization_enabled else "evaluation_only"
            block = max(int(self.spec.validation_block_steps), 1)

            while request.optimization_enabled:
                estimated_step = max(self.p99_gradient_step_s, 0.0)
                if monotonic() + estimated_step >= compute_deadline:
                    stop_reason = "deadline"
                    break
                if not self._gradient_step(request.fixed_count, initial[: request.fixed_count]):
                    stop_reason = "numerical_error"
                    break
                steps += 1
                if steps % block == 0:
                    candidate = np.asarray(variable.numpy(), dtype=np.float64)
                    accepted = False
                    # Backtrack toward the last safe best when an Adam block
                    # overshoots or violates a hard constraint.  Never let a
                    # rejected candidate become the start of the next block.
                    for fraction in (1.0, 0.5, 0.25, 0.1):
                        if monotonic() >= compute_deadline:
                            break
                        trial = best_path + fraction * (candidate - best_path)
                        trial[: request.fixed_count] = initial[: request.fixed_count]
                        trial = self.safety_gateway.repair(
                            trial, request.fixed_count, request
                        )
                        variable.assign(trial)
                        trial_safety = self.safety_gateway.validate(trial, request)
                        trial_objective = self._loss_value()
                        trial_information = self._posterior_information_value()
                        information_floor = (
                            initial_information * self.spec.posterior_information_floor_ratio
                            if initial_information > 0.0 else -math.inf
                        )
                        if (
                            trial_safety.safe
                            and trial_information >= information_floor
                            and trial_objective
                            < best_objective - self.spec.objective_improvement_tolerance
                        ):
                            best_path = trial.copy()
                            best_objective = trial_objective
                            best_information = trial_information
                            best_safety = trial_safety
                            accepted_steps = steps
                            accepted = True
                            break
                    if not accepted:
                        variable.assign(best_path)

            # A short flight segment may end with fewer than ``block`` new
            # steps.  Evaluate that partial tail block in the reserved safety
            # window instead of silently discarding all of its movement.
            if steps > accepted_steps and steps % block != 0 and monotonic() < deadline:
                candidate = np.asarray(variable.numpy(), dtype=np.float64)
                accepted = False
                for fraction in (1.0, 0.5, 0.25, 0.1):
                    if monotonic() >= deadline:
                        break
                    trial = best_path + fraction * (candidate - best_path)
                    trial[: request.fixed_count] = initial[: request.fixed_count]
                    trial = self.safety_gateway.repair(
                        trial, request.fixed_count, request
                    )
                    variable.assign(trial)
                    trial_safety = self.safety_gateway.validate(trial, request)
                    trial_objective = self._loss_value()
                    trial_information = self._posterior_information_value()
                    information_floor = (
                        initial_information * self.spec.posterior_information_floor_ratio
                        if initial_information > 0.0 else -math.inf
                    )
                    if (
                        trial_safety.safe
                        and trial_information >= information_floor
                        and trial_objective
                        < best_objective - self.spec.objective_improvement_tolerance
                    ):
                        best_path = trial.copy()
                        best_objective = trial_objective
                        best_information = trial_information
                        best_safety = trial_safety
                        accepted_steps = steps
                        accepted = True
                        break
                if not accepted:
                    variable.assign(best_path)

            if (
                self.spec.enable_lbfgs_polish
                and monotonic() + max(self.p99_gradient_step_s * 2.0, 0.05) < compute_deadline
            ):
                variable.assign(best_path)
                trace = optimize_model(
                    self.method.sgpr,
                    max_steps=max(int(self.spec.lbfgs_polish_steps), 1),
                    optimize_hparams=False,
                    optimizer="scipy.L-BFGS-B",
                    verbose=False,
                )
                polish_steps = int(len(np.asarray(trace).reshape(-1)))
                steps += polish_steps
                candidate = np.asarray(variable.numpy(), dtype=np.float64)
                candidate = self.safety_gateway.repair(candidate, request.fixed_count, request)
                variable.assign(candidate)
                candidate_safety = self.safety_gateway.validate(candidate, request)
                candidate_objective = self._loss_value()
                candidate_information = self._posterior_information_value()
                information_floor = (
                    initial_information * self.spec.posterior_information_floor_ratio
                    if initial_information > 0.0 else -math.inf
                )
                if (
                    candidate_safety.safe
                    and candidate_information >= information_floor
                    and candidate_objective
                    < best_objective - self.spec.objective_improvement_tolerance
                ):
                    best_path = candidate.copy()
                    best_objective = candidate_objective
                    best_information = candidate_information
                    best_safety = candidate_safety
                    accepted_steps = steps
                stop_reason = "lbfgs_polish"

            # Publication always gets a fresh full hard-gate evaluation.  The
            # intermediate block cache is deliberately bypassed here.
            final_safety = self.safety_gateway.validate(best_path, request, force=True)
            if not final_safety.safe:
                best_path = initial
                best_objective = initial_objective
                best_safety = self.safety_gateway.validate(initial, request, force=True)
                accepted_steps = 0
                stop_reason = "unsafe_final_candidate_rejected"
            else:
                best_safety = final_safety

            elapsed = monotonic() - start
            deadline_met = monotonic() <= deadline
            if not deadline_met:
                best_path = initial
                best_objective = initial_objective
                best_safety = initial_safety
                accepted_steps = 0
                stop_reason = "late_result_rejected"
            variable.assign(best_path)
            gradient_time_s = max(self._total_gradient_time_s - gradient_time_before, 0.0)
            validation_time_s = max(
                self.safety_gateway.total_validation_time_s - validation_time_before,
                0.0,
            )
            return PlanResult(
                request_id=request.request_id, path_q=best_path,
                objective=best_objective, initial_objective=initial_objective,
                gradient_steps=steps, model_version=request.model_snapshot.version,
                elapsed_s=elapsed, deadline_monotonic_s=deadline,
                deadline_met=deadline_met,
                improved=best_objective < initial_objective - self.spec.objective_improvement_tolerance,
                stop_reason=stop_reason, safety=best_safety,
                gradient_steps_accepted=accepted_steps,
                gradient_budget_s=gradient_budget_s,
                gradient_time_s=gradient_time_s,
                safety_validation_time_s=validation_time_s,
            )


class DeadlinePlannerWorker:
    """Non-blocking control-side guard around a potentially slow TensorFlow job.

    Python cannot safely kill a TensorFlow operation in the middle of a device
    kernel.  The control thread therefore waits only until the command cut-off,
    returns the known-safe incumbent, and permanently rejects the late future.
    A single worker prevents overlapping optimizations of the same GPflow model.
    """

    def __init__(self, planner: AnytimeContinuousSGP):
        self.planner = planner
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sgptools-continuous-planner")
        self._future: Optional[Future] = None
        self._future_request_id: Optional[int] = None
        self._rejected_requests = set()
        self._lock = threading.Lock()

    def plan(self, request: PlanRequest) -> PlanResult:
        started = monotonic()
        # Validate and cache the incumbent before launching work.  A timeout
        # can then return immediately without spending post-deadline time in
        # terrain validation.
        prepared_fallback = self.planner.fallback_result(request, "prepared_incumbent")
        if request.optimization_enabled and not self.planner.has_gradient_window(request):
            return replace(prepared_fallback, stop_reason="insufficient_gradient_window",
                           elapsed_s=monotonic() - started)
        with self._lock:
            if self._future is not None and self._future.done():
                self._future = None
                self._future_request_id = None
            if self._future is not None:
                return replace(prepared_fallback, stop_reason="worker_busy_incumbent",
                               elapsed_s=monotonic() - started)
            self._future_request_id = request.request_id
            self._future = self._executor.submit(self.planner.optimize, request)
            future = self._future
        # The optimizer itself stops gradients at its publication deadline and
        # spends the reserved tail on final hard validation.  The controller
        # must therefore wait until the actual hard deadline, not stop waiting
        # at the same internal compute cut-off.
        timeout = max(request.mission.hard_deadline_monotonic_s - monotonic(), 0.0)
        try:
            result: PlanResult = future.result(timeout=timeout)
        except TimeoutError:
            with self._lock:
                self._rejected_requests.add(request.request_id)
            return replace(
                prepared_fallback,
                stop_reason="deadline_fallback",
                elapsed_s=monotonic() - request.submitted_monotonic_s,
                deadline_met=monotonic() <= request.mission.hard_deadline_monotonic_s,
            )
        with self._lock:
            rejected = request.request_id in self._rejected_requests
            self._future = None
            self._future_request_id = None
        if rejected or result.request_id != request.request_id:
            return replace(prepared_fallback, stop_reason="stale_result_rejected",
                           elapsed_s=monotonic() - started)
        if result.model_version != request.model_snapshot.version:
            return replace(prepared_fallback, stop_reason="stale_model_rejected",
                           elapsed_s=monotonic() - started)
        return result

    def warmup(self, request: PlanRequest, timeout_s: float = 60.0) -> bool:
        del timeout_s
        return self.planner.warmup(request)

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    def __enter__(self) -> "DeadlinePlannerWorker":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()


@dataclass
class _ProcessPlannerBuild:
    objective_world: np.ndarray
    initial_path_q: np.ndarray
    terrain: object
    transform_options: dict
    planner_spec: ContinuousPlannerSpec
    kernel_name: str
    kernel_lengthscale_xy: float
    kernel_lengthscale_z: float
    kernel_variance: float
    noise_variance: float


def _build_process_payload(planner: AnytimeContinuousSGP) -> _ProcessPlannerBuild:
    transform = planner.transform
    kernel = planner.method.sgpr.kernel
    if hasattr(kernel, "kernels") and len(kernel.kernels) >= 2:
        first = kernel.kernels[0]
        lengths = np.asarray(first.lengthscales.numpy(), dtype=np.float64).reshape(-1)
        kernel_name = "multiscale"
        kernel_variance = float(sum(float(child.variance.numpy()) for child in kernel.kernels))
    else:
        lengths = np.asarray(kernel.lengthscales.numpy(), dtype=np.float64).reshape(-1)
        kernel_name = "rbf"
        kernel_variance = float(kernel.variance.numpy())
    return _ProcessPlannerBuild(
        objective_world=np.asarray(planner.method.sgpr.data[0].numpy(), dtype=np.float64),
        initial_path_q=np.asarray(planner.method.sgpr.inducing_variable.Z.numpy(), dtype=np.float64),
        terrain=transform.terrain,
        transform_options={
            "sensor_model": None,
            "sensing_sampling_rate": transform.sensing_sampling_rate,
            "terrain_samples_per_segment": transform.terrain_samples_per_segment,
            "distance_budget": transform.distance_budget,
            "clearance_min": transform.clearance_min,
            "clearance_max": transform.clearance_max,
            "clearance_reference": transform.clearance_reference,
            "max_climb_angle_deg": float(np.degrees(transform.max_climb_angle)),
            "distance_weight": transform.distance_weight,
            "clearance_weight": transform.clearance_weight,
            "climb_weight": transform.climb_weight,
            "smoothness_weight": transform.smoothness_weight,
            "turn_weight": transform.turn_weight,
            "separation_weight": transform.separation_weight,
            "boundary_weight": transform.boundary_weight,
            "min_waypoint_separation": transform.min_waypoint_separation,
            "minimum_coverage_area": transform.minimum_coverage_area,
            "coverage_weight": transform.coverage_weight,
            "world_information_inputs": transform.world_information_inputs,
        },
        planner_spec=planner.spec,
        kernel_name=kernel_name,
        kernel_lengthscale_xy=float(lengths[0]),
        kernel_lengthscale_z=float(lengths[-1]),
        kernel_variance=kernel_variance,
        noise_variance=float(planner.method.sgpr.likelihood.variance.numpy()),
    )


def _request_payload(request: PlanRequest) -> dict:
    snapshot = request.model_snapshot
    def serializable(value):
        if isinstance(value, np.ndarray):
            return np.asarray(value).copy()
        if isinstance(value, dict) or hasattr(value, "items"):
            return {key: serializable(item) for key, item in value.items()}
        if isinstance(value, tuple):
            return tuple(serializable(item) for item in value)
        return value
    return {
        "request_id": request.request_id,
        "current_path_q": np.asarray(request.current_path_q),
        "fixed_count": request.fixed_count,
        "mission": request.mission,
        "incumbent_path_q": np.asarray(request.incumbent_path_q),
        "submitted_monotonic_s": request.submitted_monotonic_s,
        "optimization_enabled": request.optimization_enabled,
        "snapshot": {
            "version": snapshot.version,
            "observation_cutoff_time_s": snapshot.observation_cutoff_time_s,
            "num_observations": snapshot.num_observations,
            "active_tile_ids": snapshot.active_tile_ids,
            "kernel_parameters": dict(snapshot.kernel_parameters),
            "inducing_points": serializable(snapshot.inducing_points),
            "posterior_states": serializable(snapshot.posterior_states),
        },
    }


def _request_from_payload(payload: dict) -> PlanRequest:
    state = payload["snapshot"]
    snapshot = ModelSnapshot(
        state["version"], state["observation_cutoff_time_s"], state["num_observations"],
        tuple(state["active_tile_ids"]), state["kernel_parameters"],
        state["inducing_points"], state["posterior_states"],
    )
    return PlanRequest(
        payload["request_id"], payload["current_path_q"], payload["fixed_count"],
        payload["mission"], snapshot, payload["incumbent_path_q"],
        payload["submitted_monotonic_s"],
        payload.get("optimization_enabled", True),
    )


def _planner_process_main(build: _ProcessPlannerBuild, requests, results, ready) -> None:
    import gpflow

    transform = TerrainAwareIPPTransform(terrain=build.terrain, **build.transform_options)
    if build.kernel_name == "multiscale":
        kernel = (
            gpflow.kernels.SquaredExponential(
                lengthscales=[build.kernel_lengthscale_xy, build.kernel_lengthscale_xy,
                              build.kernel_lengthscale_z],
                variance=0.60 * build.kernel_variance,
            )
            + gpflow.kernels.SquaredExponential(
                lengthscales=[4.0 * build.kernel_lengthscale_xy,
                              4.0 * build.kernel_lengthscale_xy,
                              build.kernel_lengthscale_z],
                variance=0.40 * build.kernel_variance,
            )
        )
    else:
        kernel = gpflow.kernels.SquaredExponential(
            lengthscales=[build.kernel_lengthscale_xy, build.kernel_lengthscale_xy,
                          build.kernel_lengthscale_z],
            variance=build.kernel_variance,
        )
    method = ContinuousSGP(
        num_sensing=len(build.initial_path_q),
        X_objective=build.objective_world,
        kernel=kernel,
        noise_variance=build.noise_variance,
        transform=transform,
        X_init=build.initial_path_q,
    )
    planner = AnytimeContinuousSGP(method, transform, build.planner_spec)
    ready.set()
    while True:
        payload = requests.get()
        if payload is None:
            return
        try:
            request = _request_from_payload(payload)
            if payload.get("_command") == "warmup":
                warmed = planner.warmup(request)
                results.put((request.request_id, warmed, None if warmed else "warmup_failed"))
                continue
            result = planner.optimize(request)
            results.put((request.request_id, result, None))
        except Exception as exc:  # pragma: no cover - process isolation boundary
            results.put((payload.get("request_id", -1), None, type(exc).__name__))


class ProcessDeadlinePlannerWorker:
    """Spawn-isolated GPflow planner with strict late-result rejection."""

    def __init__(self, planner: AnytimeContinuousSGP):
        self.planner = planner
        context = mp.get_context("spawn")
        self._requests = context.Queue(maxsize=1)
        self._results = context.Queue(maxsize=2)
        self._ready = context.Event()
        self._process = context.Process(
            target=_planner_process_main,
            args=(_build_process_payload(planner), self._requests, self._results, self._ready),
            daemon=True,
            name="sgptools-continuous-planner",
        )
        self._process.start()
        self._inflight: Optional[int] = None
        self._rejected = set()
        self._ipc_times: deque[float] = deque(maxlen=128)

    @property
    def p99_ipc_s(self) -> float:
        return float(np.percentile(self._ipc_times, 99)) if self._ipc_times else 0.0

    @property
    def ready(self) -> bool:
        return self._ready.is_set() and self._process.is_alive()

    def wait_ready(self, timeout_s: float = 60.0) -> bool:
        return bool(self._ready.wait(timeout_s) and self._process.is_alive())

    def _drain(self) -> None:
        while True:
            try:
                request_id, _, _ = self._results.get_nowait()
            except queue.Empty:
                return
            self._rejected.discard(request_id)
            if self._inflight == request_id:
                self._inflight = None

    def warmup(self, request: PlanRequest, timeout_s: float = 60.0) -> bool:
        self._drain()
        if not self.wait_ready(timeout_s) or self._inflight is not None:
            return False
        payload = _request_payload(request)
        payload["_command"] = "warmup"
        self._requests.put_nowait(payload)
        self._inflight = request.request_id
        deadline = monotonic() + max(float(timeout_s), 0.0)
        while monotonic() < deadline:
            try:
                request_id, warmed, error = self._results.get(
                    timeout=max(deadline - monotonic(), 1e-6)
                )
            except queue.Empty:
                return False
            if self._inflight == request_id:
                self._inflight = None
            if request_id != request.request_id:
                continue
            return bool(error is None and warmed is True)
        return False

    def plan(self, request: PlanRequest) -> PlanResult:
        started = monotonic()
        prepared = self.planner.fallback_result(request, "prepared_incumbent")
        self._drain()
        if not self._process.is_alive():
            return replace(prepared, stop_reason="worker_process_failed",
                           elapsed_s=monotonic() - started)
        if not self.ready:
            return replace(prepared, stop_reason="worker_process_starting",
                           elapsed_s=monotonic() - started)
        if request.optimization_enabled and not self.planner.has_gradient_window(
            request, self.p99_ipc_s
        ):
            return replace(prepared, stop_reason="insufficient_gradient_window",
                           elapsed_s=monotonic() - started)
        if self._inflight is not None:
            return replace(prepared, stop_reason="worker_process_busy",
                           elapsed_s=monotonic() - started)
        ipc_start = monotonic()
        self._requests.put_nowait(_request_payload(request))
        self._ipc_times.append(monotonic() - ipc_start)
        self._inflight = request.request_id
        # The child optimizer marks a result late against the request deadline.
        # Give the result queue a small transfer grace so an internally on-time
        # result is not discarded at a soft anytime block boundary.  The
        # external control gate still compares the actual receipt/publication
        # timestamp with the hard command deadline, so this cannot authorize a
        # late flight command.
        deadline = request.mission.hard_deadline_monotonic_s + 0.05
        while True:
            remaining = max(deadline - monotonic(), 0.0)
            if remaining <= 0.0:
                self._rejected.add(request.request_id)
                return replace(
                    prepared,
                    stop_reason="deadline_fallback",
                    elapsed_s=monotonic() - request.submitted_monotonic_s,
                    deadline_met=False,
                )
            try:
                ipc_start = monotonic()
                request_id, result, error = self._results.get(timeout=remaining)
                self._ipc_times.append(monotonic() - ipc_start if result is None else 0.0)
            except queue.Empty:
                self._rejected.add(request.request_id)
                return replace(
                    prepared,
                    stop_reason="deadline_fallback",
                    elapsed_s=monotonic() - request.submitted_monotonic_s,
                    deadline_met=False,
                )
            if self._inflight == request_id:
                self._inflight = None
            if request_id in self._rejected:
                self._rejected.discard(request_id)
                continue
            if error is not None or result is None:
                return replace(prepared, stop_reason=f"worker_process_error:{error}",
                               elapsed_s=monotonic() - started)
            if request_id != request.request_id:
                continue
            if result.model_version != request.model_snapshot.version:
                return replace(prepared, stop_reason="stale_model_rejected",
                               elapsed_s=monotonic() - started)
            return replace(result, ipc_time_s=self.p99_ipc_s)

    def close(self) -> None:
        if self._process.is_alive():
            try:
                self._requests.put_nowait(None)
            except queue.Full:
                pass
            self._process.join(timeout=1.0)
        if self._process.is_alive():
            self._process.terminate()
            self._process.join(timeout=1.0)
        self._requests.close()
        self._results.close()

    def __enter__(self) -> "ProcessDeadlinePlannerWorker":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()
