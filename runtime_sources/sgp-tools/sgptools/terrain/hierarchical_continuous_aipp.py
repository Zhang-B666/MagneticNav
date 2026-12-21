"""Persistent fixed-route ContinuousSGP planning over a regional sparse map."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

import gpflow
import numpy as np

from sgptools.methods import ContinuousSGP

from .anytime_continuous_sgp import (
    AnytimeContinuousSGP,
    ContinuousPlannerSpec,
    DeadlinePlannerWorker,
    ProcessDeadlinePlannerWorker,
)
from .platform import PlanRequest, PlanResult
from .regional_sparse_map import RegionalSparseMap
from .terrain_transform import TerrainAwareIPPTransform


@dataclass(frozen=True)
class HierarchicalPlannerSpec:
    local_horizon: int = 12
    global_objective_resolution: int = 18
    worker_backend: str = "process"
    local_planner: ContinuousPlannerSpec = ContinuousPlannerSpec()


@dataclass(frozen=True)
class HierarchicalPlanReport:
    local_result: PlanResult
    global_result: Optional[PlanResult]
    active_tile_ids: Tuple[str, ...]
    global_refreshed: bool
    informative_seed_accepted: bool = False
    global_guidance_accepted: bool = False


class HierarchicalContinuousAIPP:
    """Persistent original-style fixed-route ContinuousSGP."""

    def __init__(
        self,
        regional_map: RegionalSparseMap,
        transform_template: TerrainAwareIPPTransform,
        spec: HierarchicalPlannerSpec = HierarchicalPlannerSpec(),
    ):
        self.regional_map = regional_map
        self.template = transform_template
        self.spec = spec
        self._local_worker = None
        self._local_planner: Optional[AnytimeContinuousSGP] = None
        self._local_tile_key: Optional[Tuple[str, ...]] = None
        self._cycle = 0

    def _new_transform(self) -> TerrainAwareIPPTransform:
        source = self.template
        return TerrainAwareIPPTransform(
            terrain=source.terrain,
            sensor_model=source.sensor_model,
            sensing_sampling_rate=source.sensing_sampling_rate,
            terrain_samples_per_segment=source.terrain_samples_per_segment,
            distance_budget=source.distance_budget,
            clearance_min=source.clearance_min,
            clearance_max=source.clearance_max,
            clearance_reference=source.clearance_reference,
            max_climb_angle_deg=float(np.degrees(source.max_climb_angle)),
            distance_weight=source.distance_weight,
            clearance_weight=source.clearance_weight,
            climb_weight=source.climb_weight,
            smoothness_weight=source.smoothness_weight,
            turn_weight=source.turn_weight,
            separation_weight=source.separation_weight,
            boundary_weight=source.boundary_weight,
            min_waypoint_separation=source.min_waypoint_separation,
            minimum_coverage_area=source.minimum_coverage_area,
            coverage_weight=source.coverage_weight,
            world_information_inputs=True,
        )

    @staticmethod
    def _kernel_from_request(request: PlanRequest):
        parameters = request.model_snapshot.kernel_parameters
        length_xy = float(parameters.get("lengthscale_xy", 1.0))
        length_z = float(parameters.get("lengthscale_z", length_xy))
        variance = float(parameters.get("kernel_variance", 1.0))
        if parameters.get("kernel") == "multiscale":
            return (
                gpflow.kernels.SquaredExponential(
                    lengthscales=[length_xy, length_xy, length_z],
                    variance=0.60 * variance,
                )
                + gpflow.kernels.SquaredExponential(
                    lengthscales=[4.0 * length_xy, 4.0 * length_xy, length_z],
                    variance=0.40 * variance,
                )
            )
        return gpflow.kernels.SquaredExponential(
            lengthscales=[length_xy, length_xy, length_z], variance=variance,
        )

    def _objective_world(self, points: np.ndarray, transform: TerrainAwareIPPTransform) -> np.ndarray:
        q = np.asarray(points, dtype=np.float64).reshape(-1, 3).copy()
        q[:, 2] = transform.clearance_reference
        return transform.to_world(q)

    def _build_planner(
        self,
        request: PlanRequest,
        path_q: np.ndarray,
        objective_q: np.ndarray,
        planner_spec: ContinuousPlannerSpec,
    ):
        transform = self._new_transform()
        method = ContinuousSGP(
            num_sensing=len(path_q),
            X_objective=self._objective_world(objective_q, transform),
            kernel=self._kernel_from_request(request),
            noise_variance=float(request.model_snapshot.kernel_parameters.get("noise_variance", 0.01)),
            transform=transform,
            X_init=np.asarray(path_q, dtype=np.float64),
        )
        planner = AnytimeContinuousSGP(method, transform, planner_spec)
        if self.spec.worker_backend == "process":
            worker = ProcessDeadlinePlannerWorker(planner)
        elif self.spec.worker_backend == "thread":
            worker = DeadlinePlannerWorker(planner)
        else:
            raise ValueError("worker_backend must be 'process' or 'thread'")
        return planner, worker

    def replan(self, request: PlanRequest) -> HierarchicalPlanReport:
        """Optimize one fixed waypoint array while preserving its fixed prefix."""
        self._cycle += 1
        if self._local_worker is None:
            current_q = request.current_path_q[request.fixed_count - 1]
            active = self.regional_map.activate_around(current_q)
        else:
            # Online map updates may run concurrently with the isolated planner.
            # The immutable request already records the active tile set, so a
            # prepared planner must not touch mutable mapper state here.
            active = tuple(request.model_snapshot.active_tile_ids)
        # The single ContinuousSGP still evaluates information on a fixed grid
        # spanning the complete mission.  Tile activation changes posterior
        # inputs only; it never rebuilds or replaces the fixed waypoint set.
        local_seed = np.asarray(request.incumbent_path_q, dtype=np.float64).copy()
        if self._local_worker is None:
            local_objective = self.regional_map.objective_points(
                self.spec.global_objective_resolution
            )
            self._local_planner, self._local_worker = self._build_planner(
                request, local_seed, local_objective, self.spec.local_planner
            )
            self._local_tile_key = active
        local_request = PlanRequest(
            request_id=request.request_id * 10 + 1,
            current_path_q=request.current_path_q,
            fixed_count=request.fixed_count,
            mission=request.mission,
            model_snapshot=request.model_snapshot,
            incumbent_path_q=local_seed,
            optimization_enabled=request.optimization_enabled,
        )
        if not self._local_planner.safety_gateway.validate(local_seed, local_request).safe:
            local_request = PlanRequest(
                request_id=request.request_id * 10 + 1,
                current_path_q=request.current_path_q,
                fixed_count=request.fixed_count,
                mission=request.mission,
                model_snapshot=request.model_snapshot,
                incumbent_path_q=request.incumbent_path_q,
                optimization_enabled=request.optimization_enabled,
            )
        local_result = self._local_worker.plan(local_request)
        return HierarchicalPlanReport(
            local_result,
            None,
            active,
            False,
            False,
            False,
        )

    def prepare(self, request: PlanRequest, timeout_s: float = 60.0) -> bool:
        """Build the fixed full-map planner and persistent worker pre-mission."""
        current_q = request.current_path_q[request.fixed_count - 1]
        active = self.regional_map.activate_around(current_q)
        if self._local_worker is None:
            objective = self.regional_map.objective_points(
                self.spec.global_objective_resolution
            )
            seed = np.asarray(request.incumbent_path_q, dtype=np.float64).copy()
            self._local_planner, self._local_worker = self._build_planner(
                request, seed, objective, self.spec.local_planner
            )
            self._local_tile_key = active
        if self.spec.worker_backend != "process":
            return bool(self._local_worker.warmup(request, timeout_s))
        from time import monotonic

        deadline = monotonic() + max(float(timeout_s), 0.0)
        workers = [self._local_worker] if self._local_worker is not None else []
        for worker in workers:
            if not worker.wait_ready(max(deadline - monotonic(), 0.0)):
                return False
            if not worker.warmup(request, max(deadline - monotonic(), 0.0)):
                return False
        return True

    def validate_candidate(self, path_q: np.ndarray, request: PlanRequest):
        """Run a fresh control-side hard validation before publication."""
        if self._local_planner is None:
            raise RuntimeError("planner must be prepared before validation")
        return self._local_planner.safety_gateway.validate(path_q, request, force=True)

    def close(self) -> None:
        if self._local_worker is not None:
            self._local_worker.close()

    def __enter__(self) -> "HierarchicalContinuousAIPP":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()
