"""Versioned Webots waypoint execution for the workbench."""
from dataclasses import replace
import json
import math

import numpy as np
from scipy.interpolate import RegularGridInterpolator
from scipy.ndimage import maximum_filter

from guide_map.drone import WebotsDroneEnvironment


STABLE_PROFILE = 'stable_v1'
LEGACY_PROFILE = 'legacy'
MIN_TERMINAL_DWELL_S = 0.8
NO_PROGRESS_TIMEOUT_S = 45.0
PROGRESS_DISTANCE_M = 0.2


def measured_velocity(state):
    """Horizontal magnitude and signed up velocity from the same ENU state."""
    east,north,up = state.velocity_world_mps
    horizontal = math.hypot(east,north)
    return dict(horizontal_speed_mps=horizontal if math.isfinite(horizontal) else None,
                vertical_speed_mps=float(up) if math.isfinite(up) else None)


class FlightPathError(ValueError):
    """The commanded route cannot be executed within the flight domain."""


def survey_altitudes(terrain, start, planned, clearance, margin, slope):
    """Minimum fixed-line climb/descent envelope over the *whole* polyline.

    Expand each query beyond half a sample interval and rounding to the nearest
    DEM node. A narrow roof between sparse planner waypoints must not disappear.
    """
    points = np.vstack((start, planned))
    lengths = np.linalg.norm(np.diff(points[:, :2], axis=0), axis=1)
    counts = np.maximum(1, np.ceil(lengths / 2.)).astype(int)
    ends = np.r_[0, np.cumsum(counts)]
    nodes = np.arange(ends[-1]+1)
    path = np.array([np.interp(nodes, ends, axis) for axis in points.T])
    distance = np.interp(nodes, ends, np.r_[0., np.cumsum(lengths)])
    indices, window = [], []
    for axis, coordinates in ((terrain.y_m,path[1]), (terrain.x_m,path[0])):
        step = float(axis[-1]-axis[0]) / (len(axis)-1)
        indices.append(np.clip(np.rint((coordinates-axis[0])/step).astype(int), 0, len(axis)-1))
        radius = int(np.ceil((margin+1.)/step)) + 1
        window.append(2*radius+1)
    nearby = maximum_filter(terrain.elevation_m, size=window, mode='nearest')
    floor = np.maximum(path[2], nearby[tuple(indices)]+clearance)
    # Linear-time upper envelope of the cones required by climb and descent.
    offset = distance*slope
    forward = np.maximum.accumulate(floor+offset)-offset
    heights = np.maximum.accumulate((forward-offset)[::-1])[::-1]+offset
    return distance, heights, ends


class StableWebotsFlight(WebotsDroneEnvironment):
    def __init__(self, config, terrain, bounds, output_dir):
        super().__init__(config, terrain)
        self.bounds = bounds
        self.output_dir = output_dir
        self.segment_id = 0
        self._control_target = None
        self._survey_profile = None
        self._climb_hold = False
        self.brake_at_waypoint = False
        self.velocity_control = None
        if config.get('_web_control')=='velocity_v2':
            from velocity_control import VelocityController
            self.velocity_control=VelocityController(self)
        self._height = RegularGridInterpolator(
            (terrain.y_m, terrain.x_m), terrain.elevation_m, bounds_error=False, fill_value=np.nan,
        )

    def _motor_commands(self, state, target):
        # Keep the Mavic's original ground spool-up and automatic take-off.
        if self.velocity_control is None or not self.total_waypoints:
            return super()._motor_commands(state,target)
        if np.max(np.abs(self._last_rpy[:2]))>1.25:
            raise FlightPathError('基准机姿态失稳，已终止')
        return self.velocity_control.mavic(self,state,target)

    def _clearance_floor(self, east, north):
        # A nearby vehicle can approach the waypoint over higher terrain.
        # Include the raster vertices in its acceptance area as well as the edges.
        def window(axis, coordinate):
            low = max(axis[0], coordinate - self.tolerance_m)
            high = min(axis[-1], coordinate + self.tolerance_m)
            return np.r_[low, axis[np.searchsorted(axis, low, side='right'):
                                   np.searchsorted(axis, high, side='left')], high]

        x, y = np.meshgrid(window(self.terrain.x_m, east), window(self.terrain.y_m, north))
        ground = self._height((y, x))
        if not np.isfinite(ground).all():
            raise FlightPathError('航点附近的 DEM 缺少有效高程')
        return float(ground.max()) + self.terrain_tracking_clearance_m

    def set_trajectory(self, command):
        self._survey_profile = None
        self._climb_hold = False
        self.brake_at_waypoint = False
        try:
            planned = np.asarray(command.waypoints_m, dtype=float).reshape(-1, 3)
        except (TypeError, ValueError) as error:
            raise FlightPathError('飞行执行器需要 N×3 ENU 航点') from error
        if not planned.size:
            super().set_trajectory(replace(command, terminal_dwell_s=0.0))
            return
        if not np.isfinite(planned).all():
            raise FlightPathError('飞行执行器需要有限的 N×3 ENU 航点')
        if not np.isfinite(command.speed_mps) or command.speed_mps <= 0:
            raise FlightPathError('航段速度必须为正数')
        if not np.isfinite(command.terminal_dwell_s):
            raise FlightPathError('终点停稳时间必须有限')
        east_min, east_max, north_min, north_max, up_min, up_max = self.bounds
        east, north = planned[:, 0], planned[:, 1]
        if np.any(
            (east < max(east_min, self.terrain.x_m[0])) | (east > min(east_max, self.terrain.x_m[-1]))
            | (north < max(north_min, self.terrain.y_m[0])) | (north > min(north_max, self.terrain.y_m[-1]))
        ):
            raise FlightPathError('航段超出水平飞行边界或 DEM 范围')
        effective = planned.copy()
        floors = [self._clearance_floor(x, y) for x, y in zip(east, north)]
        effective[:, 2] = np.maximum(planned[:, 2], np.maximum(floors, up_min))
        profile_info = None
        if self.config.get('_collision') and self.config.get('_web_survey_lines'):
            slope = .65*self.max_vertical_reference_speed_mps/command.speed_mps
            self._survey_profile = survey_altitudes(
                self.terrain, self._last_state.position_world_m, planned,
                self.terrain_tracking_clearance_m,
                self.tolerance_m + self.config['_collision']['body_radius_m'], slope,
            )
            distance, heights, ends = self._survey_profile
            if not np.isfinite(heights).all() or np.max(heights)>up_max+1.e-6:
                raise FlightPathError('测线中途越障所需高程超过飞行范围')
            effective[:,2] = np.maximum(effective[:,2], heights[ends[1:]])
            profile_info = dict(samples=len(distance), slope=slope, peak_m=float(np.max(heights)))
        if np.any(effective[:, 2] > up_max):
            raise FlightPathError('航点满足地形净空后会超出任务高度上限')
        dwell = max(MIN_TERMINAL_DWELL_S, command.terminal_dwell_s)
        super().set_trajectory(replace(command, waypoints_m=effective, terminal_dwell_s=dwell))
        self.segment_id += 1
        self._start_position = self._last_state.position_world_m.copy()
        if self.velocity_control is not None and self._survey_profile is None:
            # Dense planner outputs need look-ahead through smooth segments.
            # At a sharp corner, an early look-ahead can permanently miss the
            # waypoint tolerance. Brake to that corner before the next leg.
            vectors=np.diff(np.vstack((self._start_position,effective))[:,:2],axis=0)
            lengths=np.linalg.norm(vectors,axis=1)
            dots=np.sum(vectors[1:]*vectors[:-1],axis=1)
            self._corners=np.r_[dots<=.7*lengths[1:]*lengths[:-1],True]
            cumulative=np.cumsum(lengths)
            stops=np.flatnonzero(self._corners)
            upcoming=stops[np.searchsorted(stops,np.arange(len(lengths)))]
            self._until_corner=cumulative[upcoming]-cumulative
        self._last_progress_s = self._last_state.timestamp_s
        self._furthest_index = 0
        self._best_error_m = float(np.linalg.norm(effective[0] - self._start_position))
        self._control_target = None
        self._tail_distance_m = np.r_[np.cumsum(np.linalg.norm(np.diff(effective, axis=0), axis=1)[::-1])[::-1], 0.]
        with (self.output_dir / 'flight_commands.jsonl').open('a', encoding='utf-8') as log:
            log.write(json.dumps(dict(
                segment=self.segment_id, time_s=self._last_progress_s, action_id=command.action_id,
                planned_enu_m=planned.tolist(), executable_enu_m=effective.tolist(),
                survey_climb=profile_info,
                speed_mps=self.command_speed_mps, terminal_dwell_s=dwell,
            ), ensure_ascii=False, allow_nan=False) + '\n')

    def _passed_intermediate(self, position, index):
        point = self.trajectory[index]
        offset = position - point
        if np.linalg.norm(offset) <= self.tolerance_m:
            return True
        previous = self.trajectory[index - 1] if index else self._start_position
        leg = point - previous
        length = float(np.linalg.norm(leg))
        if length <= 1e-9:
            return False
        along = float(offset @ leg) / length
        return (0.0 <= along <= self.path_lookahead_m
                and np.linalg.norm(offset - along * leg / length) <= self.tolerance_m)

    def _target(self, state):
        if not self.total_waypoints or getattr(self, '_safe_hold', None):
            return super()._target(state)
        position = state.position_world_m
        last = self.total_waypoints - 1
        index = self.current_waypoint_index
        while index < last and self._passed_intermediate(position, index):
            index += 1
        if index == last and np.linalg.norm(position - self.trajectory[last]) <= self.tolerance_m:
            index += 1
        self.current_waypoint_index = index

        target = self.trajectory[min(index, last)]
        # Interpolate the look-ahead point along the path, keeping the last point fixed.
        ahead = self.path_lookahead_m - np.linalg.norm(target - position)
        if self.velocity_control is not None and self._survey_profile is None:
            self.brake_at_waypoint=bool(self._corners[min(index,last)])
            if self.brake_at_waypoint:ahead=0.
        for next_index in range(index + 1, self.total_waypoints):
            if ahead <= 0:
                break
            following = self.trajectory[next_index]
            delta = following - target
            length = float(np.linalg.norm(delta))
            if length > ahead:
                target = target + delta * (ahead / length)
                break
            target = following
            if self.velocity_control is not None and self._survey_profile is None and self._corners[next_index]:
                break
            ahead -= length
        self._climb_hold = False
        if self._survey_profile is not None and index <= last:
            distance, heights, ends = self._survey_profile
            a = self.trajectory[index-1,:2] if index else self._start_position[:2]
            leg = self.trajectory[index,:2] - a
            t = np.clip((position[:2]-a) @ leg / max(1.e-9, leg@leg), 0., 1.)
            s0, s1 = distance[ends[index]], distance[ends[index+1]]
            here = s0+t*(s1-s0)
            # Keep the horizontal controller pointed at the current waypoint,
            # but present only the next local climb objective to the motors.
            step = min(self.path_lookahead_m, max(1., 1.5*self.command_speed_mps))
            goal = min(s1, here+step)
            z = np.interp(goal, distance, heights)
            self._climb_hold = np.interp(here, distance, heights)-position[2] > 3.
            target = self.trajectory[index].copy()
            target[2] = z
            if self._climb_hold:
                target[:2] = position[:2]
            elif goal < s1:
                target[:2] = a + leg*((goal-s0)/(s1-s0))
        self._control_target = target
        return target

    def _remaining_path_distance(self, state):
        if not self.total_waypoints or getattr(self, '_safe_hold', None) or self._climb_hold:
            return 0.0
        index = min(self.current_waypoint_index, self.total_waypoints - 1)
        return float(np.linalg.norm(self.trajectory[index] - state.position_world_m) + self._tail_distance_m[index])

    def step(self):
        telemetry_count = len(self.telemetry)
        state = super().step()
        if len(self.telemetry) > telemetry_count:
            self.telemetry[-1].update(self.execution_status())
        if self.flight_failed or not self.total_waypoints:
            return state
        index = self.current_waypoint_index
        error = self._waypoint_error(state)
        if index > self._furthest_index or error <= self._best_error_m - PROGRESS_DISTANCE_M:
            self._furthest_index = index
            self._best_error_m = error
            self._last_progress_s = state.timestamp_s
        elif self.terminal_stable_since is not None or (self._climb_hold and state.velocity_world_mps[2]>.2):
            self._last_progress_s = state.timestamp_s
        elif state.timestamp_s - self._last_progress_s >= NO_PROGRESS_TIMEOUT_S:
            self.flight_failed = True
            self.failure_reason = (
                f'航段跟踪停滞：第 {self.segment_id} 段航点 '
                f'{min(index + 1, self.total_waypoints)}/{self.total_waypoints}，'
                f'{NO_PROGRESS_TIMEOUT_S:g} 个仿真秒内无有效进展，误差 {error:.2f} m'
            )
        return state

    def _waypoint_error(self, state):
        return float(np.linalg.norm(self.trajectory[min(self.current_waypoint_index, self.total_waypoints - 1)]
                                    - state.position_world_m))

    def execution_status(self):
        state = self._last_state
        control = self.velocity_control.telemetry() if self.velocity_control else dict(control_version='stock_v1')
        if not state or not self.total_waypoints:
            return dict(profile=STABLE_PROFILE, segment=self.segment_id,**control)
        index = min(self.current_waypoint_index, self.total_waypoints - 1)
        return dict(profile=STABLE_PROFILE, segment=self.segment_id, waypoint=index + 1, **control,
                    climb_hold=bool(self._climb_hold),
                    waypoints=self.total_waypoints, waypoint_enu_m=self.trajectory[index].tolist(),
                    target_enu_m=self._control_target.tolist() if self._control_target is not None else None,
                    altitude_reference_m=self.altitude_setpoint_m, error_m=self._waypoint_error(state),
                    time_without_progress_s=state.timestamp_s - self._last_progress_s)
