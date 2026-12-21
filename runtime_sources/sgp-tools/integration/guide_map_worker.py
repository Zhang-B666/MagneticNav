"""Persistent SGP-Tools worker used by the GUIDE MAP simulator.

The process uses a deliberately small JSON-lines protocol over stdin/stdout.
Only lines prefixed with ``GUIDE_MAP_RESPONSE:`` are protocol responses; this
keeps TensorFlow and third-party startup messages from corrupting the stream.
"""

from __future__ import annotations

import json
import hashlib
import math
import sys
import traceback
from time import monotonic
from typing import Any

import numpy as np

from sgptools.terrain.anytime_continuous_sgp import ContinuousPlannerSpec
from sgptools.terrain.hierarchical_continuous_aipp import (
    HierarchicalContinuousAIPP,
    HierarchicalPlannerSpec,
)
from sgptools.terrain.online_sparse_mapper import SparseMapperSpec
from sgptools.terrain.platform import (
    MagneticPreprocessor,
    MagneticPreprocessorConfig,
    MissionContext,
    ObservationBatch,
    PlanRequest,
)
from sgptools.terrain.regional_sparse_map import RegionalSparseMap, RegionalSparseMapSpec
from sgptools.terrain.route_initialization import build_kmeans_tsp_route
from sgptools.terrain.terrain_map import RasterTerrainMap
from sgptools.terrain.terrain_transform import TerrainAwareIPPTransform


RESPONSE_PREFIX = "GUIDE_MAP_RESPONSE:"
PROTOCOL_VERSION = 1


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (np.floating, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    return value


def _emit(payload: dict[str, Any]) -> None:
    print(
        RESPONSE_PREFIX
        + json.dumps(_json_safe(payload), ensure_ascii=False, allow_nan=False),
        flush=True,
    )


def _finite_list(values: np.ndarray) -> list:
    array = np.asarray(values, dtype=np.float64)
    return np.nan_to_num(array, nan=0.0, posinf=1e30, neginf=-1e30).tolist()


class GuideMapSgpSession:
    def __init__(self) -> None:
        self.terrain: RasterTerrainMap | None = None
        self.transform: TerrainAwareIPPTransform | None = None
        self.regional_map: RegionalSparseMap | None = None
        self.preprocessor: MagneticPreprocessor | None = None
        self.planner: HierarchicalContinuousAIPP | None = None
        self.path_q = np.empty((0, 3), dtype=np.float64)
        self.mission_polygon = np.empty((0, 2), dtype=np.float64)
        self.home_q = np.empty(3, dtype=np.float64)
        self.map_x_m = np.empty(0, dtype=np.float64)
        self.map_y_m = np.empty(0, dtype=np.float64)
        self.map_altitude_m = 0.0
        self.settings: dict[str, Any] = {}
        self.request_counter = 0
        self.plan_cycle = 0
        self.seed_method = "sgp_too_kmeans_tsp"
        self.seed_path_q = np.empty((0, 3), dtype=np.float64)
        self._calibration_pending: list[ObservationBatch] = []
        self._calibration_target = 0

    def close(self) -> None:
        if self.planner is not None:
            self.planner.close()
        if self.regional_map is not None:
            self.regional_map.close()
        self.planner = None
        self.regional_map = None
        self.preprocessor = None
        self.transform = None

    @staticmethod
    def _path_hash(path_q: np.ndarray) -> str:
        values = np.ascontiguousarray(np.asarray(path_q, dtype=np.float64))
        return hashlib.sha256(values.tobytes()).hexdigest()

    def _mission(self, budget_s: float, current_time_s: float) -> MissionContext:
        now = monotonic()
        deadline = now + max(float(budget_s), 0.05)
        return MissionContext(
            mission_polygon_enu_m=self.mission_polygon,
            return_home_enu_m=self.home_q,
            next_command_monotonic_s=deadline,
            cycle_cap_monotonic_s=deadline,
            energy_remaining_j=math.inf,
            cruise_speed_mps=float(self.settings["cruise_speed_mps"]),
            max_vertical_speed_mps=float(self.settings["max_vertical_speed_mps"]),
            min_turn_radius_m=float(self.settings["min_turn_radius_m"]),
            max_segment_length_m=float(self.settings["max_segment_length_m"]),
            dem_timestamp_s=0.0,
            current_time_s=float(current_time_s),
            max_dem_age_s=math.inf,
            dem_valid=True,
        )

    def _new_request(
        self,
        fixed_count: int,
        budget_s: float,
        current_time_s: float,
        optimization_enabled: bool = True,
    ) -> PlanRequest:
        assert self.regional_map is not None
        self.request_counter += 1
        self.regional_map.activate_around(self.path_q[fixed_count - 1])
        return PlanRequest(
            request_id=self.request_counter,
            current_path_q=self.path_q,
            fixed_count=int(fixed_count),
            mission=self._mission(budget_s, current_time_s),
            model_snapshot=self.regional_map.snapshot(),
            incumbent_path_q=self.path_q,
            optimization_enabled=bool(optimization_enabled),
        )

    def _segment_world(self, segment_index: int) -> np.ndarray:
        assert self.transform is not None
        if segment_index < 0 or segment_index + 1 >= len(self.path_q):
            return np.empty((0, 3), dtype=np.float64)
        _, world = self.transform.flight_path(
            self.path_q[segment_index : segment_index + 2],
            samples_per_segment=int(self.settings.get("segment_reference_points", 12)),
        )
        return np.asarray(world, dtype=np.float64)

    def initialize(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.close()
        if int(payload.get("protocol_version", -1)) != PROTOCOL_VERSION:
            raise ValueError("unsupported GUIDE MAP protocol version")

        terrain_payload = payload["terrain"]
        bounds = tuple(float(v) for v in terrain_payload["bounds_xy_m"])
        elevations = np.asarray(terrain_payload["elevation_m"], dtype=np.float64)
        # GUIDE MAP stores row 0 at ymin; RasterTerrainMap interprets row 0 as north/ymax.
        self.terrain = RasterTerrainMap(bounds, np.flipud(elevations))
        self.settings = dict(payload["settings"])
        self.mission_polygon = np.asarray(payload["mission_polygon_enu_m"], dtype=np.float64)
        self.map_x_m = np.asarray(payload["map_x_m"], dtype=np.float64)
        self.map_y_m = np.asarray(payload["map_y_m"], dtype=np.float64)
        self.map_altitude_m = float(payload["map_altitude_m"])
        self.plan_cycle = 0
        self.request_counter = 0
        self._calibration_pending = []
        initializer = str(
            self.settings.get("route_initializer", "sgp_too_kmeans_tsp")
        )
        if initializer != "sgp_too_kmeans_tsp":
            raise ValueError(f"unsupported SGP route initializer: {initializer}")
        self.seed_method = initializer

        reference_agl = float(self.settings["reference_agl_m"])
        lengthscale_xy = float(self.settings["kernel_lengthscale_xy_m"])
        waypoint_spacing = max(
            float(self.settings.get("waypoint_spacing_m", 0.5 * lengthscale_xy)),
            1.0,
        )
        self.transform = TerrainAwareIPPTransform(
            terrain=self.terrain,
            sensing_sampling_rate=int(self.settings.get("sensing_sampling_rate", 3)),
            terrain_samples_per_segment=int(self.settings.get("terrain_samples_per_segment", 18)),
            clearance_min=float(self.settings["clearance_min_m"]),
            clearance_max=float(self.settings["clearance_max_m"]),
            clearance_reference=reference_agl,
            max_climb_angle_deg=float(self.settings["max_climb_angle_deg"]),
            min_waypoint_separation=waypoint_spacing,
            world_information_inputs=True,
        )

        mapper_spec = SparseMapperSpec(
            kernel="multiscale",
            center_rule="farthest",
            linear_mean=False,
            lengthscale_xy=lengthscale_xy,
            lengthscale_z=float(self.settings["kernel_lengthscale_z_m"]),
        )
        self.regional_map = RegionalSparseMap(
            self.mission_polygon,
            RegionalSparseMapSpec(
                mapper=mapper_spec,
                noise_variance=float(self.settings.get("noise_variance", 0.02)),
                reference_z=reference_agl,
                inducing_per_tile=int(self.settings.get("inducing_per_tile", 48)),
                global_inducing=int(self.settings.get("global_inducing", 96)),
                max_active_tiles=int(self.settings.get("max_active_tiles", 9)),
            ),
            reference_surface=lambda xy: self.terrain.height_numpy(xy[:, 0], xy[:, 1])
            + reference_agl,
        )
        self._calibration_target = max(
            int(
                self.settings.get(
                    "initial_calibration_samples",
                    self.settings.get("freeze_standardizer_after", 24),
                )
            ),
            1,
        )
        self.preprocessor = MagneticPreprocessor(
            MagneticPreprocessorConfig(
                # Buffer this many physically acquired measurements, determine
                # the scaler once, then assimilate every sample in that fixed
                # coordinate system.  This mirrors the SGP-too bootstrap and
                # avoids mixing observations standardized by moving scales.
                freeze_standardizer_after=self._calibration_target,
                # Strong magnetic anomalies are the signal of interest in this
                # ideal simulator, not sensor spikes. Keep robust rejection
                # configurable and effectively disabled in the validation preset.
                outlier_mad_threshold=float(
                    self.settings.get("outlier_mad_threshold", 1.0e6)
                ),
                minimum_history_for_outliers=int(
                    self.settings.get("minimum_history_for_outliers", 25)
                ),
            )
        )
        local_spec = ContinuousPlannerSpec(
            validation_block_steps=int(self.settings.get("validation_block_steps", 5)),
            adam_learning_rate=float(self.settings.get("adam_learning_rate", 0.08)),
            minimum_safety_reserve_s=0.01,
            trust_region_lengthscale_ratio=float(
                self.settings.get("trust_region_lengthscale_ratio", 1.0)
            ),
            far_future_trust_region_lengthscale_ratio=2.0,
            vertical_trust_region_lengthscale_ratio=float(
                self.settings.get("vertical_trust_region_lengthscale_ratio", 0.10)
            ),
            posterior_information_floor_ratio=0.0,
        )
        horizon = int(self.settings.get("local_horizon", 12))
        self.planner = HierarchicalContinuousAIPP(
            self.regional_map,
            self.transform,
            HierarchicalPlannerSpec(
                local_horizon=horizon,
                global_objective_resolution=int(
                    self.settings.get("global_objective_resolution", 16)
                ),
                # This process is already isolated from the UI/physics process.
                worker_backend="thread",
                local_planner=local_spec,
            ),
        )

        start_world = np.asarray(payload["start_position_world_m"], dtype=np.float64)
        mission_bounds = (
            float(np.min(self.mission_polygon[:, 0])),
            float(np.max(self.mission_polygon[:, 0])),
            float(np.min(self.mission_polygon[:, 1])),
            float(np.max(self.mission_polygon[:, 1])),
        )
        self.path_q = build_kmeans_tsp_route(
            mission_bounds,
            start_world[:2],
            horizon,
            reference_agl,
            int(self.settings.get("seed", 0)),
        )
        start_ground = self.terrain.height_numpy(start_world[0:1], start_world[1:2])[0]
        self.path_q[0, 2] = float(start_world[2] - start_ground)
        self.home_q = self.path_q[0].copy()
        self.seed_path_q = self.path_q.copy()

        preflight_budget = float(self.settings.get("preflight_timeout_s", 60.0))
        request = self._new_request(1, preflight_budget, 0.0, optimization_enabled=False)
        warmed = bool(self.planner.prepare(request, timeout_s=preflight_budget))
        if not warmed:
            safety = self.planner.validate_candidate(self.path_q, request)
            raise RuntimeError(
                "SGP planner preflight gradient/safety warmup failed; "
                f"safe={safety.safe}, violations={list(safety.violations)}, "
                f"warnings={list(safety.warnings)}, clearance={safety.min_clearance_m:.3f}"
            )

        return {
            "ready": True,
            "warmed": warmed,
            "seed_method": self.seed_method,
            "seed_path_hash": self._path_hash(self.seed_path_q),
            "path_q": _finite_list(self.path_q),
            "next_segment_world_m": _finite_list(self._segment_world(0)),
            "model_version": int(self.regional_map.version),
            "planner_timing": {
                "p99_setup_s": float(self.planner._local_planner.p99_setup_s),
                "p99_gradient_step_s": float(
                    self.planner._local_planner.p99_gradient_step_s
                ),
                "p99_validation_s": float(
                    self.planner._local_planner.safety_gateway.p99_validation_s
                ),
            },
            "map": self.map_product(),
        }

    def _observation_batch(self, payload: dict[str, Any]) -> ObservationBatch | None:
        rows = payload.get("observations") or []
        if not rows:
            return None
        timestamps = np.asarray([row["timestamp_s"] for row in rows], dtype=np.float64)
        positions = np.asarray([row["position_world_m"] for row in rows], dtype=np.float64)
        values = np.asarray(
            [row.get("magnetic_nt", row.get("tmi_anomaly_nt", 0.0)) for row in rows],
            dtype=np.float64,
        )
        quality = np.asarray([bool(row.get("valid", True)) for row in rows], dtype=bool)
        covariance = np.zeros((len(rows), 3, 3), dtype=np.float64)
        return ObservationBatch(
            timestamps_s=timestamps,
            positions_enu_m=positions,
            magnetic_nt=values,
            position_covariance_m2=covariance,
            quality_ok=quality,
        )

    @staticmethod
    def _concatenate_batches(batches: list[ObservationBatch]) -> ObservationBatch:
        if not batches:
            raise ValueError("at least one observation batch is required")
        return ObservationBatch(
            timestamps_s=np.concatenate([batch.timestamps_s for batch in batches]),
            positions_enu_m=np.vstack([batch.positions_enu_m for batch in batches]),
            magnetic_nt=np.concatenate([batch.magnetic_nt for batch in batches]),
            position_covariance_m2=np.concatenate(
                [batch.position_covariance_m2 for batch in batches], axis=0
            ),
            quality_ok=np.concatenate([batch.quality_ok for batch in batches]),
        )

    @staticmethod
    def _slice_batch(batch: ObservationBatch, start: int, stop: int) -> ObservationBatch:
        indices = np.zeros(len(batch), dtype=bool)
        indices[int(start) : int(stop)] = True
        return batch.select(indices)

    def _assimilate_frozen_batch(self, batch: ObservationBatch) -> tuple[int, float]:
        assert self.preprocessor is not None and self.regional_map is not None
        if not len(batch):
            return 0, 0.0
        processed, standardized = self.preprocessor.process(batch)
        accepted = int(np.sum(processed.valid_mask))
        elapsed_s = float(self.regional_map.update(processed, standardized))
        return accepted, elapsed_s

    def assimilate(
        self, payload: dict[str, Any], include_map: bool = True
    ) -> dict[str, Any]:
        if self.regional_map is None or self.preprocessor is None:
            raise RuntimeError("worker has not been initialized")
        batch = self._observation_batch(payload)
        received = 0 if batch is None else len(batch)
        accepted = 0
        elapsed_s = 0.0
        if batch is not None:
            if self.preprocessor.standardizer.frozen:
                accepted, elapsed_s = self._assimilate_frozen_batch(batch)
            else:
                self._calibration_pending.append(batch)
                pending = self._concatenate_batches(self._calibration_pending)
                valid_indices = np.flatnonzero(pending.valid_mask)
                if len(valid_indices) >= self._calibration_target:
                    split = int(valid_indices[self._calibration_target - 1]) + 1
                    calibration = self._slice_batch(pending, 0, split)
                    count, elapsed = self._assimilate_frozen_batch(calibration)
                    accepted += count
                    elapsed_s += elapsed
                    if not self.preprocessor.standardizer.frozen:
                        raise RuntimeError("SGP calibration did not freeze its standardizer")
                    if split < len(pending):
                        remainder = self._slice_batch(pending, split, len(pending))
                        count, elapsed = self._assimilate_frozen_batch(remainder)
                        accepted += count
                        elapsed_s += elapsed
                    self._calibration_pending = []
        buffered = sum(len(item) for item in self._calibration_pending)
        result = {
            "received": int(received),
            "accepted": accepted,
            "map_update_s": elapsed_s,
            "model_version": int(self.regional_map.version),
            "calibration_complete": bool(self.preprocessor.standardizer.frozen),
            "calibration_buffered": int(buffered),
            "calibration_target": int(self._calibration_target),
        }
        if include_map:
            result["map"] = self.map_product()
        return result

    def map_product(self) -> dict[str, Any]:
        if self.regional_map is None or self.preprocessor is None:
            return {
                "x_m": _finite_list(self.map_x_m),
                "y_m": _finite_list(self.map_y_m),
                "mean_nt": [],
                "std_nt": [],
                "valid": False,
                "model_version": 0,
                "sample_count": 0,
            }
        xx, yy = np.meshgrid(self.map_x_m, self.map_y_m)
        points = np.column_stack(
            (
                xx.ravel(),
                yy.ravel(),
                np.full(xx.size, self.map_altitude_m, dtype=np.float64),
            )
        )
        mean_std, variance_std = self.regional_map.predict(
            points, with_variance=True, mutate_cache=False
        )
        scale = float(self.preprocessor.standardizer.scale)
        center = float(self.preprocessor.standardizer.center)
        mean_nt = mean_std.reshape(xx.shape) * scale + center
        std_nt = np.sqrt(np.maximum(variance_std.reshape(xx.shape), 0.0)) * scale
        sample_count = int(self.regional_map.num_observations)
        return {
            "x_m": _finite_list(self.map_x_m),
            "y_m": _finite_list(self.map_y_m),
            "mean_nt": _finite_list(mean_nt),
            "std_nt": _finite_list(std_nt),
            "valid": sample_count >= 3,
            "model_version": int(self.regional_map.version),
            "sample_count": sample_count,
            "observation_cutoff_s": float(
                self.regional_map.observation_cutoff_time_s
                if sample_count
                else 0.0
            ),
        }

    def replan(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.planner is None or self.regional_map is None or self.terrain is None:
            raise RuntimeError("worker has not been initialized")
        shadow_report = self.regional_map.poll_shadow_update()
        # Planning must not pay the display-grid prediction cost before its
        # hard deadline starts.  The map product is generated once, after the
        # candidate has been accepted or rejected.
        update = self.assimilate(payload, include_map=False)
        self.plan_cycle += 1
        shadow_requested = False
        shadow_every = max(int(self.settings.get("shadow_update_every", 2)), 1)
        if self.plan_cycle > 1 and self.plan_cycle % shadow_every == 0:
            shadow_requested = bool(self.regional_map.request_shadow_update())
        fixed_count = int(payload["fixed_count"])
        if fixed_count >= len(self.path_q):
            return {**update, "mission_complete": True, "path_q": _finite_list(self.path_q)}

        current_world = np.asarray(payload["current_position_world_m"], dtype=np.float64)
        xmin = float(np.min(self.mission_polygon[:, 0]))
        xmax = float(np.max(self.mission_polygon[:, 0]))
        ymin = float(np.min(self.mission_polygon[:, 1]))
        ymax = float(np.max(self.mission_polygon[:, 1]))
        # The physical controller is allowed a small tracking tolerance at a
        # boundary waypoint.  Project that measured endpoint onto the nearest
        # valid planning state; the PyBullet adapter still prepends the exact
        # physical position when it executes the returned segment.
        planner_x = float(np.clip(current_world[0], xmin, xmax))
        planner_y = float(np.clip(current_world[1], ymin, ymax))
        ground = self.terrain.height_numpy(
            np.asarray([planner_x]), np.asarray([planner_y])
        )[0]
        measured_agl = float(current_world[2] - ground)
        planner_agl = float(
            np.clip(
                measured_agl,
                float(self.settings["clearance_min_m"]),
                float(self.settings["clearance_max_m"]),
            )
        )
        self.path_q[fixed_count - 1] = [
            planner_x,
            planner_y,
            planner_agl,
        ]
        budget_s = float(payload.get("planning_budget_s", 1.0))
        incumbent_path = self.path_q.copy()
        request = self._new_request(
            fixed_count,
            budget_s,
            float(payload.get("simulation_time_s", 0.0)),
            optimization_enabled=True,
        )
        report = self.planner.replan(request)
        result = report.local_result
        control_deadline_met = monotonic() <= request.mission.hard_deadline_monotonic_s
        model_is_current = bool(
            result.model_version == request.model_snapshot.version
            and request.model_snapshot.version == self.regional_map.version
        )
        published = bool(
            result.safety.safe
            and result.deadline_met
            and control_deadline_met
            and model_is_current
        )
        if published:
            self.path_q = np.asarray(result.path_q, dtype=np.float64).copy()
        suffix_start = max(fixed_count, 0)
        if suffix_start < len(self.path_q):
            suffix_move = np.linalg.norm(
                self.path_q[suffix_start:] - incumbent_path[suffix_start:], axis=1
            )
            max_suffix_move_m = float(np.max(suffix_move))
        else:
            max_suffix_move_m = 0.0
        fallback_reasons: list[str] = []
        if not result.safety.safe:
            fallback_reasons.append("unsafe")
        if not result.deadline_met or not control_deadline_met:
            fallback_reasons.append("late")
        if not model_is_current:
            fallback_reasons.append("stale_model")
        audit = {
            "cycle": int(self.plan_cycle),
            "seed_method": self.seed_method,
            "fixed_count": int(fixed_count),
            "received_observations": int(update["received"]),
            "assimilated_observations": int(update["accepted"]),
            "model_version": int(request.model_snapshot.version),
            "observation_cutoff_s": float(request.model_snapshot.observation_cutoff_time_s),
            "incumbent_path_hash": self._path_hash(incumbent_path),
            "candidate_path_hash": self._path_hash(np.asarray(result.path_q)),
            "published_path_hash": self._path_hash(self.path_q),
            "published": published,
            "fallback_reason": "+".join(fallback_reasons),
            "max_suffix_move_m": max_suffix_move_m,
            "planning_budget_s": float(budget_s),
            "current_anchor_projection_m": float(
                np.linalg.norm(
                    np.asarray([planner_x, planner_y, ground + planner_agl])
                    - current_world
                )
            ),
            "gradient_steps": int(result.gradient_steps),
            "gradient_steps_accepted": int(result.gradient_steps_accepted),
            "objective": float(result.objective),
            "initial_objective": float(result.initial_objective),
            "improved": bool(result.improved),
            "stop_reason": str(result.stop_reason),
            "deadline_met": bool(result.deadline_met),
            "control_deadline_met": bool(control_deadline_met),
            "model_is_current": bool(model_is_current),
            "safe": bool(result.safety.safe),
            "shadow_update_requested": shadow_requested,
            "shadow_update_committed": bool(
                shadow_report is not None and shadow_report.accepted
            ),
        }
        segment_index = fixed_count - 1
        return {
            **update,
            "map": self.map_product(),
            "mission_complete": False,
            "path_q": _finite_list(self.path_q),
            "next_segment_world_m": _finite_list(self._segment_world(segment_index)),
            "audit": audit,
            "plan": {
                "objective": float(result.objective),
                "initial_objective": float(result.initial_objective),
                "gradient_steps": int(result.gradient_steps),
                "gradient_steps_accepted": int(result.gradient_steps_accepted),
                "elapsed_s": float(result.elapsed_s),
                "deadline_met": bool(result.deadline_met),
                "control_deadline_met": bool(control_deadline_met),
                "model_is_current": bool(model_is_current),
                "published": published,
                "fallback_reason": "+".join(fallback_reasons),
                "improved": bool(result.improved),
                "stop_reason": str(result.stop_reason),
                "safe": bool(result.safety.safe),
                "min_clearance_m": float(result.safety.min_clearance_m),
                "path_length_m": float(result.safety.path_length_m),
                "gradient_budget_s": float(result.gradient_budget_s),
                "gradient_time_s": float(result.gradient_time_s),
                "safety_validation_time_s": float(result.safety_validation_time_s),
                "ipc_time_s": float(result.ipc_time_s),
                "max_suffix_move_m": max_suffix_move_m,
                "planning_budget_s": float(budget_s),
                "global_refreshed": bool(report.global_refreshed),
                "informative_seed_accepted": bool(report.informative_seed_accepted),
                "global_guidance_accepted": bool(report.global_guidance_accepted),
            },
        }


def main() -> int:
    session = GuideMapSgpSession()
    try:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            request: dict[str, Any] = {}
            try:
                request = json.loads(line)
                command = str(request.get("command", "")).upper()
                payload = request.get("payload") or {}
                if command == "INIT":
                    result = session.initialize(payload)
                elif command == "UPDATE":
                    result = session.assimilate(payload)
                elif command == "MAP":
                    result = {"map": session.map_product()}
                elif command == "REPLAN":
                    result = session.replan(payload)
                elif command == "SHUTDOWN":
                    result = {"closed": True}
                    _emit(
                        {
                            "request_id": request.get("request_id"),
                            "ok": True,
                            "result": result,
                        }
                    )
                    break
                else:
                    raise ValueError(f"unknown command: {command}")
                _emit(
                    {
                        "request_id": request.get("request_id"),
                        "ok": True,
                        "result": result,
                    }
                )
            except Exception as exc:
                traceback.print_exc(file=sys.stderr)
                _emit(
                    {
                        "request_id": request.get("request_id"),
                        "ok": False,
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
