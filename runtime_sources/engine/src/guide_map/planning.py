from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, Sequence

import numpy as np

from .models import DroneState, MagneticSample, TerrainModel, TrajectoryCommand
from .mapping import sgp_map_axes

if TYPE_CHECKING:
    from .sgp_bridge import SgpWorkerClient


@dataclass(frozen=True)
class PlannerContext:
    flight_bounds_m: tuple[float, float, float, float, float, float]
    coordinate_frame: str = "ENU"


@dataclass(frozen=True)
class PlannerInput:
    current_state: DroneState
    new_samples: Sequence[MagneticSample]
    history_view: Sequence[MagneticSample]
    remaining_budget_s: float | None = None


class PlannerAdapter(Protocol):
    """The only contract a future IPP implementation must satisfy."""

    def reset(self, context: PlannerContext) -> None: ...

    def request_trajectory(self, planner_input: PlannerInput) -> TrajectoryCommand: ...


class FixedLawnmowerPlanner:
    """Deterministic acceptance-test path. It is deliberately not an IPP method."""

    def __init__(self, config: dict[str, Any]):
        planner_cfg = config["planner"]
        x_min, x_max = (float(value) for value in planner_cfg["x_limits_m"])
        altitude = float(planner_cfg["altitude_m"])
        y_lines = [float(value) for value in planner_cfg["y_lines_m"]]
        waypoints: list[list[float]] = []
        for index, y_value in enumerate(y_lines):
            endpoints = (x_min, x_max) if index % 2 == 0 else (x_max, x_min)
            if not waypoints:
                waypoints.append([endpoints[0], y_value, altitude])
            waypoints.append([endpoints[1], y_value, altitude])
            if index + 1 < len(y_lines):
                waypoints.append([endpoints[1], y_lines[index + 1], altitude])
        self.command = TrajectoryCommand(
            waypoints_m=np.asarray(waypoints, dtype=float),
            speed_mps=float(planner_cfg.get("speed_mps", 3.0)),
        )
        self.context: PlannerContext | None = None

    def reset(self, context: PlannerContext) -> None:
        self.context = context

    def request_trajectory(self, planner_input: PlannerInput) -> TrajectoryCommand:
        del planner_input
        return self.command


class ReplayPlanner:
    def __init__(self, waypoints_m: np.ndarray):
        self.command = TrajectoryCommand(np.asarray(waypoints_m, dtype=float))

    def reset(self, context: PlannerContext) -> None:
        del context

    def request_trajectory(self, planner_input: PlannerInput) -> TrajectoryCommand:
        del planner_input
        return self.command


class SgpAIPPPlanner:
    """Segment-by-segment adapter around the isolated SGP-Tools worker."""

    manages_mission_segments = True

    def __init__(
        self,
        config: dict[str, Any],
        runtime: "SgpWorkerClient",
        terrain: TerrainModel,
    ):
        self.config = config
        self.runtime = runtime
        self.terrain = terrain
        self.context: PlannerContext | None = None
        self.path_q = np.empty((0, 3), dtype=float)
        self.completed_segments = 0
        self._initial_segment_issued = False
        self.mission_complete = False
        self.last_error = ""
        self.status_text = "SGP等待初始化"
        self.planning_pending = False
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="guide-map-sgp-plan")
        self._pending_future: Future | None = None

    @property
    def current_waypoint_index(self) -> int:
        return min(self.completed_segments + 1, max(len(self.path_q) - 1, 0))

    @property
    def total_waypoints(self) -> int:
        return max(len(self.path_q) - 1, 1)

    def reset(self, context: PlannerContext) -> None:
        self.context = context
        self.path_q = np.empty((0, 3), dtype=float)
        self.completed_segments = 0
        self._initial_segment_issued = False
        self.mission_complete = False
        self.last_error = ""
        self.status_text = "SGP等待初始化"
        self.planning_pending = False
        if self._pending_future is not None:
            self._pending_future.cancel()
            self._pending_future = None

    def _map_axes(self) -> tuple[np.ndarray, np.ndarray]:
        return sgp_map_axes(self.config)

    def _command(self, segment_world: np.ndarray) -> TrajectoryCommand:
        points = np.asarray(segment_world, dtype=float).reshape(-1, 3)
        if len(points) and np.allclose(points[0], points[-1]):
            points = points[-1:]
        return TrajectoryCommand(
            waypoints_m=points,
            speed_mps=float(self.config["planner"].get("speed_mps", 3.0)),
        )

    def _fallback_segment(self, current_state: DroneState) -> TrajectoryCommand:
        next_index = self.completed_segments + 1
        if next_index >= len(self.path_q):
            self.mission_complete = True
            return self._command(np.empty((0, 3), dtype=float))
        target_q = self.path_q[next_index]
        target_z = self.terrain.height_at(float(target_q[0]), float(target_q[1])) + float(
            target_q[2]
        )
        return self._command(
            np.vstack(
                (
                    np.asarray(current_state.position_world_m, dtype=float),
                    [target_q[0], target_q[1], target_z],
                )
            )
        )

    def request_trajectory(self, planner_input: PlannerInput) -> TrajectoryCommand:
        if not self._initial_segment_issued:
            x_m, y_m = self._map_axes()
            altitude = float(
                self.config["visualization"].get(
                    "map_altitude_m", self.config["planner"]["altitude_m"]
                )
            )
            visual = self.config.get("visualization", {})
            if visual.get("map_altitude_mode") == "highest_terrain_clearance":
                altitude=float(np.nanmax(self.terrain.elevation_m))+float(visual.get("map_clearance_m",30.))
                step=float(visual.get("map_altitude_round_m",.5))
                altitude=float(np.ceil(altitude/step)*step)
            initialized = self.runtime.initialize(
                planner_input.current_state, x_m, y_m, altitude
            )
            self.path_q = np.asarray(initialized["path_q"], dtype=float)
            self._initial_segment_issued = True
            # SGP-too plans before every committed segment, including segment
            # one.  The former adapter skipped this call and sent its seed
            # directly to the vehicle, which was only an interface smoke test.
            try:
                result = self.runtime.replan(
                    tuple(planner_input.new_samples),
                    self.path_q.copy(),
                    1,
                    planner_input.current_state,
                )
                self.path_q = np.asarray(result["path_q"], dtype=float)
                plan = dict(result.get("plan") or {})
                self.status_text = (
                    "SGP完整流程已启动，"
                    f"首航段规划梯度步{plan.get('gradient_steps', 0)}，"
                    f"{'已发布' if plan.get('published', False) else '使用安全初始后缀'}"
                )
                self.last_error = ""
                return self._command(
                    np.asarray(result["next_segment_world_m"], dtype=float)
                )
            except Exception as exc:
                self.last_error = str(exc)
                self.status_text = "SGP首航段规划失败，使用已验证的原生初始后缀"
                return self._command(
                    np.asarray(initialized["next_segment_world_m"], dtype=float)
                )

        if self._pending_future is not None:
            if not self._pending_future.done():
                self.planning_pending = True
                self.status_text = "SGP正在后台重规划，无人机保持当前航点"
                return self._command(np.empty((0, 3), dtype=float))
            future = self._pending_future
            self._pending_future = None
            self.planning_pending = False
            try:
                result = future.result()
                if result.get("mission_complete", False):
                    self.mission_complete = True
                    self.status_text = "SGP任务完成"
                    return self._command(np.empty((0, 3), dtype=float))
                self.path_q = np.asarray(result["path_q"], dtype=float)
                plan = dict(result.get("plan") or {})
                self.status_text = (
                    f"SGP地图v{result.get('model_version', 0)}，"
                    f"第{self.completed_segments + 1}航段，梯度步{plan.get('gradient_steps', 0)}"
                )
                self.last_error = ""
                return self._command(
                    np.asarray(result["next_segment_world_m"], dtype=float)
                )
            except Exception as exc:
                self.last_error = str(exc)
                self.status_text = "SGP重规划失败，继续安全后缀"
                return self._fallback_segment(planner_input.current_state)

        self.completed_segments += 1
        if self.completed_segments >= len(self.path_q) - 1:
            self.mission_complete = True
            self.status_text = "SGP任务完成"
            return self._command(np.empty((0, 3), dtype=float))

        fixed_count = self.completed_segments + 1
        self.planning_pending = True
        self.status_text = "SGP正在后台更新地图并重规划"
        self._pending_future = self._executor.submit(
            self.runtime.replan,
            tuple(planner_input.new_samples),
            self.path_q.copy(),
            fixed_count,
            planner_input.current_state,
        )
        return self._command(np.empty((0, 3), dtype=float))

    def close(self) -> None:
        if self._pending_future is not None:
            self._pending_future.cancel()
            self._pending_future = None
        self._executor.shutdown(wait=False, cancel_futures=True)


def create_planner(
    config: dict[str, Any],
    sgp_runtime: "SgpWorkerClient | None" = None,
    terrain: TerrainModel | None = None,
) -> PlannerAdapter:
    provider = str(config["planner"].get("provider", "fixed_lawnmower"))
    if provider == "fixed_lawnmower":
        return FixedLawnmowerPlanner(config)
    if provider == "sgp_aipp":
        if sgp_runtime is None or terrain is None:
            raise ValueError("SGP-AIPP planner requires a worker runtime and terrain")
        return SgpAIPPPlanner(config, sgp_runtime, terrain)
    raise ValueError(
        f"Planner provider '{provider}' is not bundled. Inject a PlannerAdapter implementation for IPP."
    )
