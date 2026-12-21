"""Terrain-aware transform for differentiable 2.5-D AIPP."""

from __future__ import annotations

from typing import Optional

import numpy as np
import tensorflow as tf
from gpflow.config import default_float

from sgptools.core.transformations import Transform
from .terrain_map import GaussianTerrainMap


def _safe_norm(value: tf.Tensor, axis: int) -> tf.Tensor:
    """Differentiable Euclidean norm with a finite gradient at zero."""
    value = tf.convert_to_tensor(value)
    return tf.sqrt(
        tf.reduce_sum(tf.square(value), axis=axis) + tf.cast(1e-12, value.dtype)
    )


class TerrainAwareIPPTransform(Transform):
    """Map ``(x, y, AGL)`` waypoints to a safe terrain-draped 3-D path.

    Information is still modeled in 2-D. For kernel evaluation, the transform
    returns ground-projected sensing locations. Flight costs are computed on a
    dense 3-D path with altitude ``terrain(x, y) + AGL``.
    """

    def __init__(
        self,
        terrain: GaussianTerrainMap,
        sensor_model: Optional[Transform] = None,
        sensing_sampling_rate: int = 2,
        terrain_samples_per_segment: int = 16,
        distance_budget: Optional[float] = None,
        clearance_min: float = 0.7,
        clearance_max: float = 2.5,
        clearance_reference: float = 1.2,
        max_climb_angle_deg: float = 32.0,
        distance_weight: float = 500.0,
        clearance_weight: float = 250.0,
        climb_weight: float = 120.0,
        smoothness_weight: float = 2.0,
        turn_weight: float = 0.35,
        separation_weight: float = 3.0,
        boundary_weight: float = 300.0,
        min_waypoint_separation: float = 0.25,
        minimum_coverage_area: Optional[float] = None,
        coverage_weight: float = 40.0,
        world_information_inputs: bool = False,
        Xu_fixed: Optional[np.ndarray] = None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        if sensing_sampling_rate < 2:
            raise ValueError("sensing_sampling_rate must be at least 2")
        if terrain_samples_per_segment < 3:
            raise ValueError("terrain_samples_per_segment must be at least 3")
        if not clearance_min < clearance_max:
            raise ValueError("clearance_min must be smaller than clearance_max")
        self.terrain = terrain
        self.sensor_model = sensor_model
        self.sensing_sampling_rate = int(sensing_sampling_rate)
        self.terrain_samples_per_segment = int(terrain_samples_per_segment)
        self.distance_budget = distance_budget
        self.clearance_min = float(clearance_min)
        self.clearance_max = float(clearance_max)
        self.clearance_reference = float(clearance_reference)
        self.max_climb_angle = np.deg2rad(max_climb_angle_deg)
        self.distance_weight = float(distance_weight)
        self.clearance_weight = float(clearance_weight)
        self.climb_weight = float(climb_weight)
        self.smoothness_weight = float(smoothness_weight)
        self.turn_weight = float(turn_weight)
        self.separation_weight = float(separation_weight)
        self.boundary_weight = float(boundary_weight)
        self.min_waypoint_separation = float(min_waypoint_separation)
        self.minimum_coverage_area = minimum_coverage_area
        self.coverage_weight = float(coverage_weight)
        self.world_information_inputs = bool(world_information_inputs)
        self.num_fixed = 0
        self.Xu_fixed = None
        if Xu_fixed is not None:
            self.update_Xu_fixed(Xu_fixed)

    def update_Xu_fixed(self, Xu_fixed: np.ndarray) -> None:
        fixed = np.asarray(Xu_fixed, dtype=np.float64)
        if fixed.ndim == 3:
            fixed = fixed[0]
        if fixed.ndim != 2 or fixed.shape[1] != 3:
            raise ValueError("Xu_fixed must have shape (1, n, 3) or (n, 3)")
        self.num_fixed = fixed.shape[0]
        if self.Xu_fixed is None:
            self.Xu_fixed = tf.Variable(
                fixed,
                trainable=False,
                shape=tf.TensorShape([None, 3]),
                dtype=default_float(),
            )
        else:
            self.Xu_fixed.assign(tf.constant(fixed, dtype=default_float()))

    def _full_q(self, Xu: tf.Tensor) -> tf.Tensor:
        q = tf.reshape(tf.cast(Xu, default_float()), (-1, 3))
        if self.Xu_fixed is not None:
            q = tf.concat([self.Xu_fixed, q[self.num_fixed:]], axis=0)
        return q

    @staticmethod
    def _interpolate(q: tf.Tensor, samples_per_segment: int) -> tf.Tensor:
        alpha = tf.linspace(
            tf.cast(0.0, q.dtype), tf.cast(1.0, q.dtype), samples_per_segment
        )
        segments = (
            q[:-1, None, :] * (1.0 - alpha[None, :, None])
            + q[1:, None, :] * alpha[None, :, None]
        )
        # Retain one copy of shared segment endpoints.
        head = segments[:, :-1, :]
        return tf.concat([tf.reshape(head, (-1, 3)), q[-1:, :]], axis=0)

    def to_world_tf(self, q: tf.Tensor) -> tf.Tensor:
        q = tf.reshape(tf.cast(q, default_float()), (-1, 3))
        z = self.terrain.height_tf(q[:, 0], q[:, 1]) + q[:, 2]
        return tf.concat([q[:, :2], z[:, None]], axis=1)

    def to_world(self, q: np.ndarray) -> np.ndarray:
        q_arr = np.asarray(q, dtype=np.float64).reshape(-1, 3)
        z = self.terrain.height_numpy(q_arr[:, 0], q_arr[:, 1]) + q_arr[:, 2]
        return np.column_stack((q_arr[:, :2], z))

    def _slope_safe_world_tf(self, q_dense: tf.Tensor):
        """Build the lowest terrain-safe altitude profile respecting climb limits.

        The backward pass raises points before an upcoming ascent (look-ahead
        pre-climb); the forward pass prevents an overly steep descent. This
        turns the climb limit into a structural guarantee instead of relying
        only on an optimizer penalty.
        """
        xy = q_dense[:, :2]
        ground = self.terrain.height_tf(xy[:, 0], xy[:, 1])
        requested_z = ground + q_dense[:, 2]
        horizontal = _safe_norm(xy[1:] - xy[:-1], axis=1)
        limits = horizontal * tf.tan(tf.cast(self.max_climb_angle, q_dense.dtype))

        reversed_z = tf.reverse(requested_z, axis=[0])
        reversed_limits = tf.reverse(limits, axis=[0])

        def raise_for_future(previous, values):
            requested, allowed_change = values
            return tf.maximum(requested, previous - allowed_change)

        backward_tail = tf.scan(
            raise_for_future,
            (reversed_z[1:], reversed_limits),
            initializer=reversed_z[0],
        )
        backward = tf.reverse(
            tf.concat([reversed_z[:1], backward_tail], axis=0), axis=[0]
        )
        forward_tail = tf.scan(
            raise_for_future,
            (backward[1:], limits),
            initializer=backward[0],
        )
        safe_z = tf.concat([backward[:1], forward_tail], axis=0)
        safe_agl = safe_z - ground
        safe_q_dense = tf.concat([xy, safe_agl[:, None]], axis=1)
        safe_world = tf.concat([xy, safe_z[:, None]], axis=1)
        return safe_q_dense, safe_world

    def flight_path_tf(self, Xu: tf.Tensor, samples_per_segment: Optional[int] = None):
        q = self._full_q(Xu)
        q_dense = self._interpolate(
            q, samples_per_segment or self.terrain_samples_per_segment
        )
        return self._slope_safe_world_tf(q_dense)

    def flight_path(self, q: np.ndarray, samples_per_segment: int = 60):
        # The publication safety gateway is intentionally NumPy-only.  The
        # TensorFlow equivalent remains in ``flight_path_tf`` for gradients,
        # while this path avoids graph/eager overhead on every control cycle.
        q_arr = np.asarray(q, dtype=np.float64).reshape(-1, 3)
        if len(q_arr) == 1:
            q_dense = q_arr.copy()
        else:
            alpha = np.linspace(0.0, 1.0, int(samples_per_segment), dtype=np.float64)
            segments = (
                q_arr[:-1, None, :] * (1.0 - alpha[None, :, None])
                + q_arr[1:, None, :] * alpha[None, :, None]
            )
            q_dense = np.concatenate((segments[:, :-1, :].reshape(-1, 3), q_arr[-1:]), axis=0)
        xy = q_dense[:, :2]
        ground = self.terrain.height_numpy(xy[:, 0], xy[:, 1])
        requested_z = ground + q_dense[:, 2]
        if len(q_dense) == 1:
            safe_z = requested_z
        else:
            horizontal = np.linalg.norm(np.diff(xy, axis=0), axis=1)
            limits = horizontal * np.tan(self.max_climb_angle)
            backward = requested_z.copy()
            for index in range(len(backward) - 2, -1, -1):
                backward[index] = max(backward[index], backward[index + 1] - limits[index])
            safe_z = backward.copy()
            for index in range(1, len(safe_z)):
                safe_z[index] = max(safe_z[index], safe_z[index - 1] - limits[index - 1])
        safe_q_dense = np.column_stack((xy, safe_z - ground))
        safe_world = np.column_stack((xy, safe_z))
        return safe_q_dense, safe_world

    def segment_flight_time(
        self,
        q_start: np.ndarray,
        q_end: np.ndarray,
        cruise_speed_mps: float,
        max_vertical_speed_mps: float,
        samples_per_segment: int = 120,
    ) -> float:
        """Estimate terrain-following time under horizontal and vertical limits.

        Each dense sub-segment must satisfy both speed limits, so its duration
        is the larger of horizontal cruise time and vertical motion time.
        """
        cruise = float(cruise_speed_mps)
        vertical = float(max_vertical_speed_mps)
        if cruise <= 0.0 or vertical <= 0.0:
            raise ValueError("flight speeds must be positive")
        q = np.vstack((
            np.asarray(q_start, dtype=np.float64).reshape(1, 3),
            np.asarray(q_end, dtype=np.float64).reshape(1, 3),
        ))
        _, world = self.flight_path(q, samples_per_segment=max(2, int(samples_per_segment)))
        delta = np.diff(world, axis=0)
        if not len(delta):
            return 0.0
        horizontal_s = np.linalg.norm(delta[:, :2], axis=1) / cruise
        vertical_s = np.abs(delta[:, 2]) / vertical
        return float(np.maximum(horizontal_s, vertical_s).sum())

    def expand(self, Xu: tf.Tensor, expand_sensor_model: bool = True, **kwargs):
        q = self._full_q(Xu)
        if not expand_sensor_model:
            # ContinuousSGP returns planning coordinates (x, y, AGL); use
            # ``to_world`` for visualization and physical metrics.
            return q
        if self.sensing_sampling_rate > 2:
            q = self._interpolate(q, self.sensing_sampling_rate)
        if self.world_information_inputs:
            # A magnetometer observes the field at its absolute 3-D position;
            # unlike a camera, it has no ground-projected square footprint.
            _, world = self._slope_safe_world_tf(q)
            return world
        if self.sensor_model is not None:
            return self.sensor_model.expand(q)
        return q[:, :2]

    def aggregate(self, k: tf.Tensor) -> tf.Tensor:
        if self.sensor_model is not None:
            return self.sensor_model.aggregate(k)
        return k

    def distance(self, Xu: tf.Tensor) -> tf.Tensor:
        _, world = self.flight_path_tf(Xu)
        return tf.reduce_sum(_safe_norm(world[1:] - world[:-1], axis=1))

    def constraints(self, Xu: tf.Tensor) -> tf.Tensor:
        q = self._full_q(Xu)
        dtype = q.dtype
        xmin, xmax, ymin, ymax = self.terrain.bounds
        penalty = tf.cast(0.0, dtype)

        boundary_violation = (
            tf.square(tf.nn.relu(tf.cast(xmin, dtype) - q[:, 0]))
            + tf.square(tf.nn.relu(q[:, 0] - tf.cast(xmax, dtype)))
            + tf.square(tf.nn.relu(tf.cast(ymin, dtype) - q[:, 1]))
            + tf.square(tf.nn.relu(q[:, 1] - tf.cast(ymax, dtype)))
        )
        penalty += self.boundary_weight * tf.reduce_sum(boundary_violation)

        agl = q[:, 2]
        clearance_violation = (
            tf.square(tf.nn.relu(tf.cast(self.clearance_min, dtype) - agl))
            + tf.square(tf.nn.relu(agl - tf.cast(self.clearance_max, dtype)))
        )
        penalty += self.clearance_weight * tf.reduce_sum(clearance_violation)

        q_dense, world = self.flight_path_tf(q)
        dense_ground = self.terrain.height_tf(world[:, 0], world[:, 1])
        dense_clearance = world[:, 2] - dense_ground
        dense_clearance_violation = (
            tf.square(tf.nn.relu(tf.cast(self.clearance_min, dtype) - dense_clearance))
            + tf.square(tf.nn.relu(dense_clearance - tf.cast(self.clearance_max, dtype)))
        )
        penalty += self.clearance_weight * tf.reduce_mean(dense_clearance_violation)
        segment_vectors = world[1:] - world[:-1]
        segment_lengths = _safe_norm(segment_vectors, axis=1)
        path_length = tf.reduce_sum(segment_lengths)
        if self.distance_budget is not None:
            excess = tf.nn.relu(path_length - tf.cast(self.distance_budget, dtype))
            penalty += self.distance_weight * tf.square(excess)

        horizontal = _safe_norm(segment_vectors[:, :2], axis=1)
        climb_limit = horizontal * tf.tan(tf.cast(self.max_climb_angle, dtype))
        climb_excess = tf.nn.relu(tf.abs(segment_vectors[:, 2]) - climb_limit)
        penalty += self.climb_weight * tf.reduce_sum(tf.square(climb_excess))

        world_nodes = self.to_world_tf(q)
        # Empty slices naturally reduce to zero for horizons shorter than
        # three, avoiding a symbolic Python branch under ``tf.function``.
        second_difference = world_nodes[2:, 2] - 2.0 * world_nodes[1:-1, 2] + world_nodes[:-2, 2]
        penalty += self.smoothness_weight * tf.reduce_sum(tf.square(second_difference))
        xy_second_difference = q[2:, :2] - 2.0 * q[1:-1, :2] + q[:-2, :2]
        penalty += self.turn_weight * tf.reduce_sum(tf.square(xy_second_difference))

        node_separation = _safe_norm(q[1:, :2] - q[:-1, :2], axis=1)
        separation_violation = tf.nn.relu(
            tf.cast(self.min_waypoint_separation, dtype) - node_separation
        )
        penalty += self.separation_weight * tf.reduce_sum(tf.square(separation_violation))

        if self.minimum_coverage_area is not None:
            x_span = tf.reduce_max(q[:, 0]) - tf.reduce_min(q[:, 0])
            y_span = tf.reduce_max(q[:, 1]) - tf.reduce_min(q[:, 1])
            coverage_area = x_span * y_span
            coverage_violation = tf.nn.relu(
                tf.cast(self.minimum_coverage_area, dtype) - coverage_area
            )
            scale = tf.cast(max(self.minimum_coverage_area, 1e-9), dtype)
            penalty += self.coverage_weight * tf.square(
                coverage_violation / scale
            )

        # A weak preference prevents altitude from drifting to the upper bound
        # while still allowing extra clearance when it shortens/smooths a route.
        preference = agl - tf.cast(self.clearance_reference, dtype)
        penalty += 0.05 * self.clearance_weight * tf.reduce_mean(tf.square(preference))
        return -penalty

    def sensor_points_for_waypoint(self, q_waypoint: np.ndarray) -> np.ndarray:
        q = tf.constant(np.asarray(q_waypoint, dtype=np.float64).reshape(-1, 3),
                        dtype=default_float())
        if self.world_information_inputs:
            return self.to_world(q.numpy())
        if self.sensor_model is None:
            return q[:, :2].numpy()
        return self.sensor_model.expand(q).numpy()

    def sensor_points_for_segment(
        self,
        q_start: np.ndarray,
        q_end: np.ndarray,
        num_samples: int,
    ) -> np.ndarray:
        """Return terrain-safe absolute 3-D sampling points along one segment."""
        q = np.vstack((
            np.asarray(q_start, dtype=np.float64).reshape(1, 3),
            np.asarray(q_end, dtype=np.float64).reshape(1, 3),
        ))
        _, world = self.flight_path(q, samples_per_segment=max(2, int(num_samples)))
        return world
