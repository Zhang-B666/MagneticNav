"""Long-horizon simulation and real-log replay for hierarchical continuous AIPP."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic, monotonic_ns
from typing import Dict, List, Mapping, Optional, Protocol, Sequence

import numpy as np

from .anytime_continuous_sgp import ContinuousPlannerSpec
from .hierarchical_continuous_aipp import (
    HierarchicalContinuousAIPP,
    HierarchicalPlannerSpec,
)
from .latency import DelayedMeasurementBuffer, LatencyConfig
from .magnetic_field import MagneticAnomalyField
from .online_sparse_mapper import SparseMapperSpec
from .platform import (
    LogReplay,
    MagneticPreprocessor,
    MagneticPreprocessorConfig,
    MapProductExporter,
    MissionContext,
    ObservationBatch,
    PlanRequest,
    ReplayConfig,
)
from .regional_sparse_map import RegionalSparseMap, RegionalSparseMapSpec
from .route_initialization import build_kmeans_tsp_route
from .terrain_map import GaussianTerrainMap
from .terrain_transform import TerrainAwareIPPTransform


def _path_hash(value: np.ndarray) -> str:
    array = np.ascontiguousarray(np.asarray(value, dtype=np.float64))
    return hashlib.sha256(array.tobytes()).hexdigest()


@dataclass(frozen=True)
class LongRangeAIPPConfig:
    seed: int = 100
    bounds_m: tuple[float, float, float, float] = (-100.0, 100.0, -100.0, 100.0)
    decisions: int = 11
    local_horizon: int = 12
    global_route_anchor_count: Optional[int] = None
    global_anchor_count: int = 6
    enable_global_layer: bool = False
    planner_worker_backend: str = "process"
    # ``sequential`` preserves the frozen v7 behavior.  ``concurrent`` runs
    # committed-segment flight, causal map delivery and suffix planning on an
    # overlapping wall-clock schedule.
    execution_mode: str = "sequential"
    concurrent_realtime_scale: float = 1.0
    concurrent_planning_block_s: float = 1.0
    concurrent_terminal_optimization_s: float = 2.0
    # Stream observations in short micro-batches.  Updating on every single
    # arrival starves the planner on CPU-only platforms; a 0.5 s cadence remains
    # online while amortizing SGP update overhead.
    concurrent_poll_interval_s: float = 1.0
    concurrent_max_observation_age_s: float = 5.0
    reference_agl_m: float = 30.0
    clearance_min_m: float = 15.0
    clearance_max_m: float = 80.0
    terrain_max_height_m: float = 20.0
    max_climb_angle_deg: float = 15.0
    max_vertical_speed_mps: float = 5.0
    min_turn_radius_m: float = 5.0
    # Kept as an optional compatibility input.  None means that no artificial
    # total path-length limit is imposed; physical energy/return gates remain.
    local_distance_budget_m: Optional[float] = None
    cruise_speed_mps: float = 5.0
    sensor_sampling_hz: float = 2.0
    max_samples_per_segment: int = 64
    magnetometer_noise_std_nt: float = 2.0
    magnetic_sources: int = 16
    initial_calibration_samples: int = 32
    kernel_lengthscale_xy_ratio: float = 0.05
    # Optional explicit override retained for controlled experiments.  Normal
    # missions derive the initial value from the map ratio above.
    kernel_lengthscale_xy_m: Optional[float] = None
    kernel_lengthscale_z_m: float = 90.0
    waypoint_spacing_lengthscale_ratio: float = 0.5
    trust_region_lengthscale_ratio: float = 1.0
    inducing_per_tile: int = 64
    global_inducing: int = 128
    max_active_tiles: int = 9
    command_lead_time_s: float = 0.10
    # Optional diagnostic-only cap for fast tests; production default is no cap.
    cycle_compute_cap_s: Optional[float] = None
    process_preflight_timeout_s: float = 60.0
    shadow_update_every: int = 2
    product_resolution: int = 100
    rmse_resolution: int = 100
    rmse_scaler_samples: int = 1000
    persistence_directory: Optional[str] = None
    # Benchmark-only deterministic inputs.  Defaults preserve the tutorial and
    # existing tests; paired experiments may inject the same safe initial route,
    # calibration positions, and observation-indexed noise used by baselines.
    initial_path_world_override: Optional[tuple[tuple[float, float, float], ...]] = None
    initial_calibration_world_override: Optional[tuple[tuple[float, float, float], ...]] = None
    observation_noise_z_override: Optional[tuple[float, ...]] = None
    latency: LatencyConfig = field(default_factory=LatencyConfig)

    @property
    def map_width_m(self) -> float:
        return float(self.bounds_m[1] - self.bounds_m[0])

    @property
    def map_height_m(self) -> float:
        return float(self.bounds_m[3] - self.bounds_m[2])

    @property
    def resolved_kernel_lengthscale_xy_m(self) -> float:
        if self.kernel_lengthscale_xy_m is not None:
            return float(self.kernel_lengthscale_xy_m)
        ratio = float(self.kernel_lengthscale_xy_ratio)
        if ratio <= 0.0:
            raise ValueError("kernel_lengthscale_xy_ratio must be positive")
        return ratio * min(self.map_width_m, self.map_height_m)


@dataclass
class LongRangeAIPPState:
    decision: int
    mission_time_s: float
    num_captured: int
    num_delivered: int
    num_pending: int
    model_version: int
    resident_tiles: int
    fixed_count: int
    gradient_steps: int
    gradient_steps_accepted: int
    flight_time_budget_s: float
    planning_budget_s: float
    gradient_budget_s: float
    gradient_time_s: float
    safety_validation_time_s: float
    ipc_time_s: float
    map_update_elapsed_s: float
    global_plan_elapsed_s: float
    local_plan_elapsed_s: float
    plan_elapsed_s: float
    deadline_met: bool
    control_deadline_met: bool
    plan_improved: bool
    stop_reason: str
    min_clearance_m: float
    effective_min_clearance_m: float
    max_climb_angle_deg: float
    min_turn_radius_m: float
    path_length_m: float
    predicted_energy_j: float
    global_refreshed: bool
    informative_seed_accepted: bool
    global_guidance_accepted: bool
    path_ids: np.ndarray
    seed_path_q: np.ndarray
    new_tail_id: Optional[int]
    path_q: np.ndarray

    def timeline_record(self) -> Dict[str, object]:
        return {
            "decision": self.decision,
            "mission_time_s": self.mission_time_s,
            "num_captured": self.num_captured,
            "num_delivered": self.num_delivered,
            "num_pending": self.num_pending,
            "model_version": self.model_version,
            "resident_tiles": self.resident_tiles,
            "fixed_count": self.fixed_count,
            "gradient_steps": self.gradient_steps,
            "gradient_steps_accepted": self.gradient_steps_accepted,
            "flight_time_budget_s": self.flight_time_budget_s,
            "planning_budget_s": self.planning_budget_s,
            "gradient_budget_s": self.gradient_budget_s,
            "gradient_time_s": self.gradient_time_s,
            "safety_validation_time_s": self.safety_validation_time_s,
            "ipc_time_s": self.ipc_time_s,
            "map_update_elapsed_s": self.map_update_elapsed_s,
            "global_plan_elapsed_s": self.global_plan_elapsed_s,
            "local_plan_elapsed_s": self.local_plan_elapsed_s,
            "plan_elapsed_s": self.plan_elapsed_s,
            "deadline_met": self.deadline_met,
            "control_deadline_met": self.control_deadline_met,
            "plan_improved": self.plan_improved,
            "stop_reason": self.stop_reason,
            "min_clearance_m": self.min_clearance_m,
            "effective_min_clearance_m": self.effective_min_clearance_m,
            "max_climb_angle_deg": self.max_climb_angle_deg,
            "min_turn_radius_m": self.min_turn_radius_m,
            "path_length_m": self.path_length_m,
            "predicted_energy_j": self.predicted_energy_j,
            "global_refreshed": self.global_refreshed,
            "informative_seed_accepted": self.informative_seed_accepted,
            "global_guidance_accepted": self.global_guidance_accepted,
            "path_ids": self.path_ids.tolist(),
            "seed_path_q": self.seed_path_q.tolist(),
            "new_tail_id": self.new_tail_id,
            "path_q": self.path_q.tolist(),
        }


@dataclass
class LongRangeAIPPResult:
    config: LongRangeAIPPConfig
    states: List[LongRangeAIPPState]
    initial_rmse_std: float
    final_rmse_std: float
    total_map_update_s: float
    total_planning_s: float
    deadline_misses: int
    control_deadline_violations: int
    unsafe_publications: int
    stale_results_applied: int
    unsafe_candidates_rejected: int
    improved_cycles: int
    product_paths: Mapping[str, str]
    event_records: tuple[Mapping[str, object], ...] = ()

    def summary(self) -> Dict[str, object]:
        gradient_cycles = sum(state.gradient_steps > 0 for state in self.states)
        map_times = np.asarray([state.map_update_elapsed_s for state in self.states], dtype=np.float64)
        plan_times = np.asarray([state.plan_elapsed_s for state in self.states], dtype=np.float64)
        flight_budgets = np.asarray(
            [state.flight_time_budget_s for state in self.states], dtype=np.float64
        )
        improved_rate = self.improved_cycles / gradient_cycles if gradient_cycles else 0.0
        total_update = self.total_map_update_s + self.total_planning_s
        average_update = total_update / len(self.states) if self.states else 0.0

        # Mission time is reported in physical seconds.  Sequential planning
        # and map updates stop progress and are therefore exposed; concurrent
        # work is hidden only for the portion whose event interval actually
        # overlaps a committed flight interval.  This avoids claiming that
        # nominal "online" computation was hidden without timestamp evidence.
        events = sorted(self.event_records, key=lambda row: int(row["monotonic_ns"]))
        flight_intervals: Dict[int, tuple[int, int]] = {}
        plan_starts: Dict[tuple[int, object], int] = {}
        plan_intervals: List[tuple[int, int, int]] = []
        map_intervals: List[tuple[int, int, int]] = []
        for item in events:
            cycle = int(item["cycle"])
            kind = str(item["event"])
            timestamp = int(item["monotonic_ns"])
            if kind == "FLIGHT_START":
                flight_intervals[cycle] = (timestamp, timestamp)
            elif kind == "FLIGHT_END" and cycle in flight_intervals:
                flight_intervals[cycle] = (flight_intervals[cycle][0], timestamp)
            elif kind == "PLAN_BLOCK_START":
                plan_starts[(cycle, item.get("candidate_id"))] = timestamp
            elif kind == "PLAN_BLOCK_END":
                key = (cycle, item.get("candidate_id"))
                if key in plan_starts:
                    plan_intervals.append((cycle, plan_starts.pop(key), timestamp))
            elif kind == "OBS_BATCH":
                details = item.get("details", {})
                if isinstance(details, Mapping):
                    start = details.get("update_start_monotonic_ns")
                    end = details.get("update_end_monotonic_ns")
                    if start is not None and end is not None:
                        map_intervals.append((cycle, int(start), int(end)))

        def overlap_seconds(intervals: Sequence[tuple[int, int, int]]) -> float:
            overlap_ns = 0
            for cycle, start, end in intervals:
                flight = flight_intervals.get(cycle)
                if flight is not None:
                    overlap_ns += max(0, min(end, flight[1]) - max(start, flight[0]))
            return overlap_ns / 1e9

        planning_overlap_s = min(overlap_seconds(plan_intervals), self.total_planning_s)
        map_overlap_s = min(overlap_seconds(map_intervals), self.total_map_update_s)
        exposed_planning_s = max(self.total_planning_s - planning_overlap_s, 0.0)
        exposed_map_s = max(self.total_map_update_s - map_overlap_s, 0.0)
        physical_flight_s = float(np.sum(flight_budgets))
        exposed_compute_s = exposed_planning_s + exposed_map_s
        mission_completion_s = physical_flight_s + exposed_compute_s
        planning_hidden_fraction = (
            planning_overlap_s / self.total_planning_s if self.total_planning_s > 0.0 else 0.0
        )

        def percentiles(values: np.ndarray, prefix: str) -> Dict[str, float]:
            if not len(values):
                return {f"{prefix}_p50_s": 0.0, f"{prefix}_p95_s": 0.0, f"{prefix}_p99_s": 0.0}
            return {
                f"{prefix}_p50_s": float(np.percentile(values, 50)),
                f"{prefix}_p95_s": float(np.percentile(values, 95)),
                f"{prefix}_p99_s": float(np.percentile(values, 99)),
            }

        return {
            "algorithm": "fixed_original_style_continuous_sgp",
            "execution_mode": self.config.execution_mode,
            "decisions": len(self.states),
            "captured": self.states[-1].num_captured if self.states else 0,
            "delivered": self.states[-1].num_delivered if self.states else 0,
            "initial_rmse_std": self.initial_rmse_std,
            "final_rmse_std": self.final_rmse_std,
            "map_width_m": self.config.map_width_m,
            "map_height_m": self.config.map_height_m,
            "rmse_resolution": self.config.rmse_resolution,
            "kernel_lengthscale_xy_ratio": self.config.kernel_lengthscale_xy_ratio,
            "kernel_lengthscale_xy_m": self.config.resolved_kernel_lengthscale_xy_m,
            "total_map_update_s": self.total_map_update_s,
            "total_planning_s": self.total_planning_s,
            "total_update_time_s": total_update,
            "average_update_time_s": average_update,
            "total_online_update_s": total_update,
            "physical_flight_time_s": physical_flight_s,
            "planning_overlap_s": planning_overlap_s,
            "map_update_overlap_s": map_overlap_s,
            "planning_hidden_fraction": planning_hidden_fraction,
            "exposed_planning_time_s": exposed_planning_s,
            "exposed_map_update_time_s": exposed_map_s,
            "exposed_online_compute_s": exposed_compute_s,
            "mission_completion_time_s": mission_completion_s,
            "realtime_scale": self.config.concurrent_realtime_scale,
            "deadline_misses": self.deadline_misses,
            "control_deadline_violations": self.control_deadline_violations,
            "unsafe_publications": self.unsafe_publications,
            "stale_results_applied": self.stale_results_applied,
            "unsafe_candidates_rejected": self.unsafe_candidates_rejected,
            "gradient_cycles": gradient_cycles,
            "improved_cycles": self.improved_cycles,
            "improved_gradient_cycle_rate": improved_rate,
            "minimum_clearance_m": min((state.min_clearance_m for state in self.states), default=math.inf),
            "minimum_effective_clearance_m": min(
                (state.effective_min_clearance_m for state in self.states), default=math.inf
            ),
            "maximum_climb_angle_deg": max(
                (state.max_climb_angle_deg for state in self.states), default=0.0
            ),
            "minimum_turn_radius_m": min(
                (state.min_turn_radius_m for state in self.states), default=math.inf
            ),
            "total_published_path_length_m": float(sum(state.path_length_m for state in self.states)),
            "total_predicted_energy_j": float(sum(state.predicted_energy_j for state in self.states)),
            "global_refresh_cycles": sum(state.global_refreshed for state in self.states),
            "informative_seed_acceptances": sum(
                state.informative_seed_accepted for state in self.states
            ),
            "global_guidance_acceptances": sum(
                state.global_guidance_accepted for state in self.states
            ),
            "max_resident_tiles": max((state.resident_tiles for state in self.states), default=0),
            "product_paths": dict(self.product_paths),
            **percentiles(map_times, "map_update"),
            **percentiles(plan_times, "planning"),
            **percentiles(flight_budgets, "flight_time_budget"),
        }


class LongRangeSimulationObserver(Protocol):
    """Optional live view attached to the platform-neutral simulator."""

    def on_initial(
        self,
        simulator: "LongRangeAIPPSimulator",
        initial_path_q: np.ndarray,
        calibration_world: np.ndarray,
        initial_rmse_std: float,
    ) -> None:
        ...

    def on_decision(
        self,
        simulator: "LongRangeAIPPSimulator",
        state: LongRangeAIPPState,
        delivered_world: np.ndarray,
        captured_world: np.ndarray,
    ) -> None:
        ...

    def on_complete(
        self,
        simulator: "LongRangeAIPPSimulator",
        result: LongRangeAIPPResult,
    ) -> None:
        ...


class _PhysicalPredictionView:
    def __init__(self, mapper: RegionalSparseMap, preprocessor: MagneticPreprocessor):
        self.mapper = mapper
        self.preprocessor = preprocessor

    def predict(self, X: np.ndarray, with_variance: bool = True):
        prediction = self.mapper.predict(X, with_variance=with_variance)
        scale = self.preprocessor.standardizer.scale
        center = self.preprocessor.standardizer.center
        if not with_variance:
            return prediction * scale + center
        mean, variance = prediction
        return mean * scale + center, variance * scale * scale


@dataclass(frozen=True)
class _FrozenRMSEStdEvaluator:
    """Original SGP-Tools label-space RMSE evaluator, isolated from planning."""

    query_world: np.ndarray
    truth_nt: np.ndarray
    center_nt: float
    scale_nt: float

    @classmethod
    def build(
        cls,
        query_world: np.ndarray,
        truth_nt: np.ndarray,
        sample_count: int,
        seed: int,
    ) -> "_FrozenRMSEStdEvaluator":
        truth = np.asarray(truth_nt, dtype=np.float64).reshape(-1)
        if not len(truth):
            raise ValueError("RMSEstd evaluator requires a non-empty truth grid")
        count = min(max(int(sample_count), 1), len(truth))
        rng = np.random.default_rng(int(seed))
        indices = rng.choice(len(truth), size=count, replace=False)
        labels = truth[indices]
        center = float(np.mean(labels))
        scale = max(float(np.std(labels, ddof=0)), 1e-12)
        return cls(
            np.asarray(query_world, dtype=np.float64).copy(),
            truth.copy(),
            center,
            scale,
        )

    def rmse(self, prediction_nt: np.ndarray) -> float:
        prediction = np.asarray(prediction_nt, dtype=np.float64).reshape(-1)
        if prediction.shape != self.truth_nt.shape:
            raise ValueError("prediction and full-grid truth shapes must match")
        prediction_std = (prediction - self.center_nt) / self.scale_nt
        truth_std = (self.truth_nt - self.center_nt) / self.scale_nt
        return float(np.sqrt(np.mean(np.square(prediction_std - truth_std))))


class LongRangeAIPPSimulator:
    """Fixed-waypoint simulator with a progressively frozen visited prefix."""

    def __init__(self, config: LongRangeAIPPConfig = LongRangeAIPPConfig()):
        self.config = config
        self.kernel_lengthscale_xy_m = config.resolved_kernel_lengthscale_xy_m
        self.rng = np.random.default_rng(config.seed)
        self._observation_noise_index = 0
        self.terrain = GaussianTerrainMap.random(
            config.bounds_m,
            seed=config.seed + 1,
            num_hills=10,
            max_height=config.terrain_max_height_m,
        )
        self.field = MagneticAnomalyField.random(
            config.bounds_m,
            self.terrain,
            seed=config.seed + 2,
            meters_per_unit=1.0,
            num_sources=config.magnetic_sources,
        )
        self.mission_polygon = self._mission_polygon()
        waypoint_spacing = max(
            config.waypoint_spacing_lengthscale_ratio * self.kernel_lengthscale_xy_m,
            2.0 * config.min_turn_radius_m,
            1.0,
        )
        self.transform = TerrainAwareIPPTransform(
            terrain=self.terrain,
            sensing_sampling_rate=3,
            terrain_samples_per_segment=18,
            distance_budget=config.local_distance_budget_m,
            clearance_min=config.clearance_min_m,
            clearance_max=config.clearance_max_m,
            clearance_reference=config.reference_agl_m,
            max_climb_angle_deg=config.max_climb_angle_deg,
            min_waypoint_separation=waypoint_spacing,
            world_information_inputs=True,
        )
        mapper_spec = SparseMapperSpec(
            kernel="multiscale",
            center_rule="farthest",
            # Match the original StandardScaler-space SGP baseline: unseen
            # regions begin at the zero standardized prior instead of an
            # affine plane extrapolated from a few local calibration samples.
            linear_mean=False,
            lengthscale_xy=self.kernel_lengthscale_xy_m,
            lengthscale_z=config.kernel_lengthscale_z_m,
        )
        persistence = config.persistence_directory
        self.regional_map = RegionalSparseMap(
            self.mission_polygon,
            RegionalSparseMapSpec(
                mapper=mapper_spec,
                noise_variance=0.02,
                reference_z=config.reference_agl_m,
                inducing_per_tile=config.inducing_per_tile,
                global_inducing=config.global_inducing,
                max_active_tiles=config.max_active_tiles,
                persistence_directory=persistence,
            ),
            reference_surface=lambda xy: self.terrain.height_numpy(xy[:, 0], xy[:, 1])
            + config.reference_agl_m,
        )
        self.preprocessor = MagneticPreprocessor(
            MagneticPreprocessorConfig(
                freeze_standardizer_after=config.initial_calibration_samples,
            )
        )
        local_spec = ContinuousPlannerSpec(
            validation_block_steps=5,
            adam_learning_rate=0.08,
            minimum_safety_reserve_s=0.01,
            trust_region_lengthscale_ratio=config.trust_region_lengthscale_ratio,
            far_future_trust_region_lengthscale_ratio=2.0,
            posterior_information_floor_ratio=0.0,
        )
        self.hierarchical = HierarchicalContinuousAIPP(
            self.regional_map,
            self.transform,
            HierarchicalPlannerSpec(
                local_horizon=config.local_horizon,
                worker_backend=config.planner_worker_backend,
                local_planner=local_spec,
            ),
        )
        self.buffer = DelayedMeasurementBuffer(config.latency, seed=config.seed + 3)
        self.global_anchor_route_q = self._build_global_anchor_route()
        self.initial_path_ids = np.arange(config.local_horizon, dtype=np.int64)
        self._rmse_evaluator: Optional[_FrozenRMSEStdEvaluator] = None

    def _mission_polygon(self) -> np.ndarray:
        xmin, xmax, ymin, ymax = self.config.bounds_m
        return np.array([[xmin, ymin], [xmax, ymin], [xmax, ymax], [xmin, ymax]], dtype=np.float64)

    def _build_global_anchor_route(self) -> np.ndarray:
        """Build the fixed original-SGP route once: start + global k-means/TSP."""
        cfg = self.config
        if cfg.initial_path_world_override is not None:
            world = np.asarray(cfg.initial_path_world_override, dtype=np.float64)
            if world.shape != (cfg.local_horizon, 3) or not np.all(np.isfinite(world)):
                raise ValueError(
                    "initial_path_world_override must contain finite (local_horizon, 3) coordinates"
                )
            ground = self.terrain.height_numpy(world[:, 0], world[:, 1])
            return np.column_stack((world[:, :2], world[:, 2] - ground))
        xmin, xmax, ymin, ymax = cfg.bounds_m
        margin_x = 0.08 * (xmax - xmin)
        margin_y = 0.08 * (ymax - ymin)
        start_xy = np.array([xmin + margin_x, ymin + margin_y], dtype=np.float64)
        return build_kmeans_tsp_route(
            cfg.bounds_m,
            start_xy,
            cfg.local_horizon,
            cfg.reference_agl_m,
            cfg.seed,
        )

    def _initial_path(self) -> np.ndarray:
        return self.global_anchor_route_q.copy()

    def _initial_calibration(self, start_q: np.ndarray) -> ObservationBatch:
        count = self.config.initial_calibration_samples
        if self.config.initial_calibration_world_override is not None:
            world = np.asarray(
                self.config.initial_calibration_world_override, dtype=np.float64
            )
            if world.shape != (count, 3) or not np.all(np.isfinite(world)):
                raise ValueError(
                    "initial_calibration_world_override must match initial_calibration_samples"
                )
        else:
            angle = np.linspace(0.0, 2.0 * np.pi, count, endpoint=False)
            radius = max(self.config.min_turn_radius_m * 0.1, 0.5)
            q = np.column_stack((
                start_q[0] + radius * np.cos(angle),
                start_q[1] + radius * np.sin(angle),
                np.full(count, start_q[2]),
            ))
            world = self.transform.to_world(q)
        values = self._sample_field_world(world)
        return ObservationBatch(np.zeros(count), world, values)

    def _sample_field_world(self, world: np.ndarray) -> np.ndarray:
        positions = np.asarray(world, dtype=np.float64).reshape(-1, 3)
        override = self.config.observation_noise_z_override
        if override is None:
            return self.field.sample_world(
                positions, self.config.magnetometer_noise_std_nt, self.rng
            ).reshape(-1)
        start = self._observation_noise_index
        stop = start + len(positions)
        noise = np.asarray(override[start:stop], dtype=np.float64)
        if len(noise) != len(positions) or not np.all(np.isfinite(noise)):
            raise ValueError("observation_noise_z_override is too short or non-finite")
        self._observation_noise_index = stop
        values = self.field.evaluate_world(positions).reshape(-1)
        return values + noise * self.config.magnetometer_noise_std_nt

    def _capture_segment(self, first_q: np.ndarray, second_q: np.ndarray, start_time_s: float):
        _, world = self.transform.flight_path(np.vstack((first_q, second_q)), samples_per_segment=120)
        duration = self.transform.segment_flight_time(
            first_q,
            second_q,
            self.config.cruise_speed_mps,
            self.config.max_vertical_speed_mps,
            samples_per_segment=120,
        )
        count = int(np.clip(
            math.ceil(duration * self.config.sensor_sampling_hz),
            2,
            self.config.max_samples_per_segment,
        ))
        indices = np.linspace(0, len(world) - 1, count).round().astype(int)
        positions = world[indices]
        capture_times = np.linspace(start_time_s, start_time_s + duration, count)
        values = self._sample_field_world(positions).reshape(-1, 1)
        return positions, values, capture_times, duration

    def _next_segment_flight_time(self, path_q: np.ndarray, current_index: int) -> float:
        q = np.asarray(path_q, dtype=np.float64).reshape(-1, 3)
        index = int(current_index)
        if index < 0 or index + 1 >= len(q):
            return 0.0
        return self.transform.segment_flight_time(
            q[index],
            q[index + 1],
            self.config.cruise_speed_mps,
            self.config.max_vertical_speed_mps,
        )

    def _planning_budget(self, flight_time_s: float) -> float:
        budget = max(float(flight_time_s) - self.config.command_lead_time_s, 1e-4)
        # This optional cap exists only for explicit diagnostic runs.  The
        # production default is None and therefore uses the complete segment.
        if self.config.cycle_compute_cap_s is not None:
            budget = min(budget, max(float(self.config.cycle_compute_cap_s), 1e-4))
        return budget

    def _prepare_rmse_evaluator(self) -> _FrozenRMSEStdEvaluator:
        query, truth, _ = self.field.reference_surface(
            self.terrain,
            self.config.rmse_resolution,
            self.config.reference_agl_m,
        )
        return _FrozenRMSEStdEvaluator.build(
            query,
            truth,
            self.config.rmse_scaler_samples,
            self.config.seed + 1009,
        )

    def evaluate_rmse_std(self) -> float:
        """Evaluate the current map on the frozen full-grid RMSEstd protocol."""
        if self._rmse_evaluator is None:
            raise RuntimeError("RMSEstd evaluator is not initialized")
        prediction_std = self.regional_map.predict(
            self._rmse_evaluator.query_world,
            with_variance=False,
            mutate_cache=False,
        )
        prediction_nt = self.preprocessor.standardizer.inverse_transform(prediction_std)
        return self._rmse_evaluator.rmse(prediction_nt)

    def _mission_context(self, budget_s: float) -> MissionContext:
        now = monotonic()
        deadline = now + max(float(budget_s), 1e-4)
        return MissionContext(
            mission_polygon_enu_m=self.mission_polygon,
            return_home_enu_m=self._initial_path()[0],
            next_command_monotonic_s=deadline,
            cycle_cap_monotonic_s=deadline,
            energy_remaining_j=math.inf,
            cruise_speed_mps=self.config.cruise_speed_mps,
            max_vertical_speed_mps=self.config.max_vertical_speed_mps,
            min_turn_radius_m=self.config.min_turn_radius_m,
            dem_timestamp_s=0.0,
            current_time_s=0.0,
            max_dem_age_s=math.inf,
            dem_valid=True,
        )

    def run(
        self,
        output_directory: Optional[str | Path] = None,
        verbose: bool = False,
        observer: Optional[LongRangeSimulationObserver] = None,
    ) -> LongRangeAIPPResult:
        if self.config.execution_mode == "concurrent":
            from .concurrent_simulation import run_concurrent

            return run_concurrent(self, output_directory, verbose, observer)
        if self.config.execution_mode != "sequential":
            raise ValueError("execution_mode must be 'sequential' or 'concurrent'")
        cfg = self.config
        if cfg.decisions > cfg.local_horizon - 1:
            raise ValueError(
                "fixed 12-point mode supports at most local_horizon - 1 flight segments; "
                f"got decisions={cfg.decisions}, local_horizon={cfg.local_horizon}"
            )
        self._rmse_evaluator = self._prepare_rmse_evaluator()
        self.preprocessor.standardizer.set_frozen(
            self._rmse_evaluator.center_nt,
            self._rmse_evaluator.scale_nt,
        )
        path_q = self._initial_path()
        path_ids = self.initial_path_ids.copy()
        calibration = self._initial_calibration(path_q[0])
        processed, standardized = self.preprocessor.process(calibration)
        total_map = self.regional_map.update(processed, standardized)
        captured = len(calibration)
        delivered = len(calibration)
        mission_time = 0.0
        states: List[LongRangeAIPPState] = []
        event_records: List[Dict[str, object]] = []
        total_plan = 0.0
        deadline_misses = unsafe_publications = improved_cycles = 0
        control_deadline_violations = stale_results_applied = unsafe_candidates_rejected = 0

        initial_rmse_std = self.evaluate_rmse_std()

        def emit(
            *,
            cycle: int,
            event: str,
            mission_time_s: float,
            segment_id: str,
            request_id: str,
            model_version: int,
            observation_cutoff_s: Optional[float] = None,
            candidate_id: Optional[str] = None,
            status: str = "ok",
            reason: Optional[str] = None,
            details: Optional[Mapping[str, object]] = None,
        ) -> None:
            event_records.append({
                "run_id": f"sequential_ours-{cfg.seed}",
                "task_id": str(cfg.seed),
                "method": "sequential_ours",
                "cycle": int(cycle),
                "event": event,
                "monotonic_ns": monotonic_ns(),
                "mission_time_s": float(mission_time_s),
                "segment_id": segment_id,
                "request_id": request_id,
                "model_version": int(model_version),
                "observation_cutoff_s": (
                    None if observation_cutoff_s is None else float(observation_cutoff_s)
                ),
                "candidate_id": candidate_id,
                "status": status,
                "reason": reason,
                "details": {} if details is None else dict(details),
            })

        if observer is not None:
            observer.on_initial(
                self,
                path_q.copy(),
                calibration.positions_enu_m.copy(),
                initial_rmse_std,
            )

        preflight_budget = max(cfg.process_preflight_timeout_s, 1.0)
        preflight_request = PlanRequest(
            request_id=0,
            current_path_q=path_q,
            fixed_count=1,
            mission=self._mission_context(preflight_budget),
            model_snapshot=self.regional_map.snapshot(),
            incumbent_path_q=path_q,
        )
        if not self.hierarchical.prepare(preflight_request, cfg.process_preflight_timeout_s):
            raise RuntimeError("continuous planner worker preflight timed out")

        for decision in range(cfg.decisions):
            cycle = decision + 1
            segment_id = f"A{decision:02d}-A{decision + 1:02d}"
            request_root = f"{cfg.seed}:{cycle}"
            cycle_map_elapsed = 0.0
            delivered_world = np.empty((0, 3), dtype=np.float64)
            self.regional_map.poll_shadow_update()
            if decision and decision % max(cfg.shadow_update_every, 1) == 0:
                self.regional_map.request_shadow_update()

            seed_path_q = path_q.copy()
            seed_path_ids = path_ids.copy()
            fixed_count = decision + 1
            flight_time_budget = self._next_segment_flight_time(seed_path_q, decision)
            budget = self._planning_budget(flight_time_budget)
            planning_snapshot = self.regional_map.snapshot()
            request = PlanRequest(
                request_id=decision + 1,
                current_path_q=seed_path_q,
                fixed_count=fixed_count,
                mission=self._mission_context(budget),
                model_snapshot=planning_snapshot,
                incumbent_path_q=seed_path_q,
            )
            candidate_id = f"{request_root}:block-1"
            emit(
                cycle=cycle,
                event="PLAN_BLOCK_START",
                mission_time_s=mission_time,
                segment_id=segment_id,
                request_id=request_root,
                model_version=planning_snapshot.version,
                observation_cutoff_s=planning_snapshot.observation_cutoff_time_s,
                candidate_id=candidate_id,
            )
            report = self.hierarchical.replan(request)
            control_deadline_met = monotonic() <= request.mission.hard_deadline_monotonic_s
            control_deadline_violations += int(not control_deadline_met)
            plan = report.local_result
            global_elapsed = 0.0 if report.global_result is None else report.global_result.elapsed_s
            cycle_plan_elapsed = global_elapsed + plan.elapsed_s
            total_plan += cycle_plan_elapsed
            if not plan.deadline_met:
                deadline_misses += 1
            model_is_current = plan.model_version == request.model_snapshot.version
            accepted = bool(
                plan.safety.safe
                and plan.deadline_met
                and control_deadline_met
                and model_is_current
            )
            if accepted:
                path_q = np.asarray(plan.path_q).copy()
            else:
                unsafe_candidates_rejected += 1
            # Unsafe candidates are rejected and therefore never counted as a
            # publication; the previous safe route remains active.
            improved_cycles += int(plan.improved)

            published_path = path_q.copy()
            committed_hash = _path_hash(published_path[decision : decision + 2])
            emit(
                cycle=cycle,
                event="PLAN_BLOCK_END",
                mission_time_s=mission_time,
                segment_id=segment_id,
                request_id=request_root,
                model_version=plan.model_version,
                observation_cutoff_s=planning_snapshot.observation_cutoff_time_s,
                candidate_id=candidate_id,
                status="completed" if plan.deadline_met else "late",
                reason=plan.stop_reason,
                details={
                    "elapsed_s": cycle_plan_elapsed,
                    "safe": plan.safety.safe,
                    "improved": plan.improved,
                },
            )
            emit(
                cycle=cycle,
                event="VALIDATE",
                mission_time_s=mission_time,
                segment_id=segment_id,
                request_id=request_root,
                model_version=plan.model_version,
                observation_cutoff_s=planning_snapshot.observation_cutoff_time_s,
                candidate_id=candidate_id,
                status="safe" if plan.safety.safe else "rejected",
                reason=None if plan.safety.safe else ",".join(plan.safety.violations),
                details={"safe": plan.safety.safe},
            )
            emit(
                cycle=cycle,
                event="PUBLISH" if accepted else "FALLBACK",
                mission_time_s=mission_time,
                segment_id=segment_id,
                request_id=request_root,
                model_version=plan.model_version,
                observation_cutoff_s=planning_snapshot.observation_cutoff_time_s,
                candidate_id=candidate_id if accepted else "incumbent",
                status="accepted" if accepted else "executed",
                reason=None if accepted else "unsafe_or_late_or_stale",
                details={
                    "safe": plan.safety.safe,
                    "on_time": bool(plan.deadline_met and control_deadline_met),
                    "fresh": model_is_current,
                    "current_request": True,
                    "committed_segment_hash": committed_hash,
                    "observation_age_s": max(
                        mission_time - planning_snapshot.observation_cutoff_time_s, 0.0
                    ),
                },
            )
            emit(
                cycle=cycle,
                event="SEGMENT_COMMIT",
                mission_time_s=mission_time,
                segment_id=segment_id,
                request_id=request_root,
                model_version=planning_snapshot.version,
                observation_cutoff_s=planning_snapshot.observation_cutoff_time_s,
                candidate_id="incumbent",
                details={"committed_segment_hash": committed_hash},
            )
            emit(
                cycle=cycle,
                event="FLIGHT_START",
                mission_time_s=mission_time,
                segment_id=segment_id,
                request_id=request_root,
                model_version=planning_snapshot.version,
                observation_cutoff_s=planning_snapshot.observation_cutoff_time_s,
                candidate_id="incumbent",
            )
            positions, values, capture_times, duration = self._capture_segment(
                path_q[decision], path_q[decision + 1], mission_time
            )
            self.buffer.enqueue(positions, values, capture_times)
            captured += len(positions)
            mission_time += duration
            # The visual state for a segment is evaluated only after that
            # segment's delayed measurements have actually reached the map.
            # This removes the former one-cycle RMSEstd display lag.
            delivery_time = max(mission_time, self.buffer.final_ready_time_s)
            X, y, capture, _ = self.buffer.release(delivery_time)
            mission_time = delivery_time
            if len(X):
                batch = ObservationBatch(capture, X, y.reshape(-1))
                processed, standardized = self.preprocessor.process(batch)
                cycle_map_elapsed = self.regional_map.update(processed, standardized)
                total_map += cycle_map_elapsed
                delivered += int(np.sum(processed.valid_mask))
                delivered_world = processed.positions_enu_m[processed.valid_mask].copy()
                updated_snapshot = self.regional_map.snapshot()
                emit(
                    cycle=cycle,
                    event="OBS_BATCH",
                    mission_time_s=delivery_time,
                    segment_id=segment_id,
                    request_id=request_root,
                    model_version=updated_snapshot.version,
                    observation_cutoff_s=updated_snapshot.observation_cutoff_time_s,
                    details={"count": int(np.sum(processed.valid_mask))},
                )
                emit(
                    cycle=cycle,
                    event="MAP_SNAPSHOT",
                    mission_time_s=delivery_time,
                    segment_id=segment_id,
                    request_id=request_root,
                    model_version=updated_snapshot.version,
                    observation_cutoff_s=updated_snapshot.observation_cutoff_time_s,
                    details={
                        "state_hash": _path_hash(updated_snapshot.inducing_points["global"])
                    },
                )
            final_snapshot = self.regional_map.snapshot()
            emit(
                cycle=cycle,
                event="FLIGHT_END",
                mission_time_s=mission_time,
                segment_id=segment_id,
                request_id=request_root,
                model_version=final_snapshot.version,
                observation_cutoff_s=final_snapshot.observation_cutoff_time_s,
                candidate_id="incumbent",
            )
            states.append(LongRangeAIPPState(
                decision=decision + 1,
                mission_time_s=mission_time,
                num_captured=captured,
                num_delivered=delivered,
                num_pending=self.buffer.pending_count,
                model_version=self.regional_map.version,
                resident_tiles=self.regional_map.resident_tile_count,
                fixed_count=fixed_count,
                gradient_steps=plan.gradient_steps,
                gradient_steps_accepted=plan.gradient_steps_accepted,
                flight_time_budget_s=flight_time_budget,
                planning_budget_s=budget,
                gradient_budget_s=plan.gradient_budget_s,
                gradient_time_s=plan.gradient_time_s,
                safety_validation_time_s=plan.safety_validation_time_s,
                ipc_time_s=plan.ipc_time_s,
                map_update_elapsed_s=cycle_map_elapsed,
                global_plan_elapsed_s=global_elapsed,
                local_plan_elapsed_s=plan.elapsed_s,
                plan_elapsed_s=cycle_plan_elapsed,
                deadline_met=plan.deadline_met,
                control_deadline_met=control_deadline_met,
                plan_improved=plan.improved,
                stop_reason=plan.stop_reason,
                min_clearance_m=plan.safety.min_clearance_m,
                effective_min_clearance_m=plan.safety.effective_min_clearance_m,
                max_climb_angle_deg=plan.safety.max_climb_angle_deg,
                min_turn_radius_m=plan.safety.min_turn_radius_m,
                path_length_m=plan.safety.path_length_m,
                predicted_energy_j=plan.safety.predicted_energy_j,
                global_refreshed=report.global_refreshed,
                informative_seed_accepted=report.informative_seed_accepted,
                global_guidance_accepted=report.global_guidance_accepted,
                path_ids=seed_path_ids,
                seed_path_q=seed_path_q,
                new_tail_id=None,
                path_q=published_path,
            ))
            if observer is not None:
                observer.on_decision(
                    self,
                    states[-1],
                    delivered_world,
                    positions.copy(),
                )
            if verbose:
                displacement_m = np.linalg.norm(
                    published_path[:, :2] - seed_path_q[:, :2], axis=1
                )
                print(
                    f"decision={decision + 1:04d} obs={delivered}/{captured} "
                    f"fixed={fixed_count}/{cfg.local_horizon} "
                    f"gradients={plan.gradient_steps}/{plan.gradient_steps_accepted} "
                    f"max_move={float(np.max(displacement_m)):.2f}m "
                    f"budget={budget:.2f}s deadline={plan.deadline_met} "
                    f"safe={plan.safety.safe} stop={plan.stop_reason}"
                )

        if self.buffer.pending_count:
            release_time = max(mission_time, self.buffer.final_ready_time_s)
            X, y, capture, _ = self.buffer.release(release_time)
            if len(X):
                batch = ObservationBatch(capture, X, y.reshape(-1))
                processed, standardized = self.preprocessor.process(batch)
                total_map += self.regional_map.update(processed, standardized)
                delivered += int(np.sum(processed.valid_mask))
                states[-1].num_delivered = delivered
                states[-1].num_pending = self.buffer.pending_count

        rmse_std = self.evaluate_rmse_std()

        products: Mapping[str, str] = {}
        if output_directory is not None:
            exporter = MapProductExporter(output_directory)
            physical = _PhysicalPredictionView(self.regional_map, self.preprocessor)
            products = exporter.export_grid(
                physical,
                cfg.bounds_m,
                cfg.product_resolution,
                lambda xy: self.terrain.height_numpy(xy[:, 0], xy[:, 1]) + cfg.reference_agl_m,
                stem=f"long_range_seed_{cfg.seed}",
            )
            timeline = exporter.export_timeline(
                (state.timeline_record() for state in states),
                stem=f"long_range_seed_{cfg.seed}_timeline",
            )
            events_path = Path(output_directory) / f"long_range_seed_{cfg.seed}_events.json"
            events_path.write_text(
                json.dumps(event_records, indent=2, allow_nan=False),
                encoding="utf-8",
            )
            products = dict(products, timeline=timeline, events=str(events_path))

        self.regional_map.flush()
        result = LongRangeAIPPResult(
            config=cfg, states=states,
            initial_rmse_std=initial_rmse_std,
            final_rmse_std=rmse_std,
            total_map_update_s=total_map, total_planning_s=total_plan,
            deadline_misses=deadline_misses,
            control_deadline_violations=control_deadline_violations,
            unsafe_publications=unsafe_publications,
            stale_results_applied=stale_results_applied,
            unsafe_candidates_rejected=unsafe_candidates_rejected,
            improved_cycles=improved_cycles,
            product_paths=products,
            event_records=tuple(event_records),
        )
        if observer is not None:
            observer.on_complete(self, result)
        return result

    def close(self) -> None:
        self.hierarchical.close()
        self.regional_map.close()


class AeromagneticLogReplayRunner:
    """Counterfactual online mapping/planning over a real recorded flight."""

    def __init__(
        self,
        regional_map: RegionalSparseMap,
        preprocessor: MagneticPreprocessor,
        planner: Optional[HierarchicalContinuousAIPP] = None,
    ):
        self.regional_map = regional_map
        self.preprocessor = preprocessor
        self.planner = planner

    def run(
        self,
        observations: ObservationBatch,
        replay: ReplayConfig = ReplayConfig(),
        initial_path_q: Optional[np.ndarray] = None,
        mission_template: Optional[MissionContext] = None,
        planning_budget_s: float = 1.0,
    ) -> List[Dict[str, object]]:
        records: List[Dict[str, object]] = []
        path = None if initial_path_q is None else np.asarray(initial_path_q, dtype=np.float64).copy()
        for decision, (arrival_time, batch) in enumerate(LogReplay(replay).batches(observations), start=1):
            processed, standardized = self.preprocessor.process(batch)
            elapsed = self.regional_map.update(processed, standardized)
            record: Dict[str, object] = {
                "decision": decision,
                "arrival_time_s": arrival_time,
                "capture_cutoff_s": processed.cutoff_time_s,
                "accepted_observations": int(np.sum(processed.valid_mask)),
                "map_version": self.regional_map.version,
                "map_update_s": elapsed,
            }
            if self.planner is not None and path is not None and mission_template is not None:
                now = monotonic()
                budget = max(float(planning_budget_s), 1e-4)
                mission = MissionContext(
                    **{
                        **mission_template.__dict__,
                        "next_command_monotonic_s": now + budget,
                        "cycle_cap_monotonic_s": now + budget,
                        "current_time_s": arrival_time,
                    }
                )
                request = PlanRequest(
                    decision, path, 1, mission, self.regional_map.snapshot(), path
                )
                plan = self.planner.replan(request).local_result
                if plan.safety.safe:
                    path = np.asarray(plan.path_q).copy()
                record.update({
                    "gradient_steps": plan.gradient_steps,
                    "deadline_met": plan.deadline_met,
                    "safe": plan.safety.safe,
                    "stop_reason": plan.stop_reason,
                    "plan_elapsed_s": plan.elapsed_s,
                    "min_clearance_m": plan.safety.min_clearance_m,
                    "model_version_used": plan.model_version,
                })
            records.append(record)
        return records
