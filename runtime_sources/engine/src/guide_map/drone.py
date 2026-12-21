from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

import numpy as np
from scipy.spatial.transform import Rotation

from .models import DroneState, TerrainModel, TrajectoryCommand


def resolve_initial_position(drone_cfg: dict[str, Any], terrain: TerrainModel) -> np.ndarray:
    """Resolve the configured launch position to absolute local-ENU altitude."""

    position = np.asarray(drone_cfg["initial_position_enu_m"], dtype=float).copy()
    altitude_mode = str(drone_cfg.get("initial_altitude_mode", "absolute")).lower()
    if altitude_mode == "agl":
        ground = terrain.height_at(float(position[0]), float(position[1]))
        if not np.isfinite(ground):
            raise ValueError("无人机初始位置位于DEM有效范围之外")
        position[2] += float(ground)
    elif altitude_mode != "absolute":
        raise ValueError(f"未知的无人机初始高度模式：{altitude_mode}")
    return position


class DroneEnvironment(Protocol):
    control_timestep_s: float
    current_waypoint_index: int
    total_waypoints: int

    def reset(self) -> DroneState: ...

    def set_trajectory(self, command: TrajectoryCommand) -> None: ...

    def step(self) -> DroneState: ...

    def is_complete(self) -> bool: ...

    def close(self) -> None: ...


class KinematicDroneEnvironment:
    """Fast deterministic fallback used by tests and non-physics previews."""

    def __init__(self, config: dict[str, Any], terrain: TerrainModel):
        drone_cfg = config["drone"]
        self.control_timestep_s = 1.0 / float(drone_cfg.get("control_hz", 48))
        self.initial_position = resolve_initial_position(drone_cfg, terrain)
        self.tolerance_m = float(drone_cfg.get("waypoint_tolerance_m", 2.0))
        self.speed_mps = 8.0
        self.trajectory = np.empty((0, 3), dtype=float)
        self.current_waypoint_index = 0
        self.total_waypoints = 0
        self.time_s = 0.0
        self.position = self.initial_position.copy()
        self.velocity = np.zeros(3)
        self.orientation = np.array([0.0, 0.0, 0.0, 1.0])

    def reset(self) -> DroneState:
        self.time_s = 0.0
        self.position = self.initial_position.copy()
        self.velocity[:] = 0.0
        self.orientation[:] = [0.0, 0.0, 0.0, 1.0]
        self.current_waypoint_index = 0
        return self._state()

    def set_trajectory(self, command: TrajectoryCommand) -> None:
        self.trajectory = np.asarray(command.waypoints_m, dtype=float)
        self.speed_mps = float(command.speed_mps)
        self.current_waypoint_index = 0
        self.total_waypoints = int(self.trajectory.shape[0])

    def _state(self) -> DroneState:
        return DroneState(
            timestamp_s=self.time_s,
            position_world_m=self.position.copy(),
            orientation_world_xyzw=self.orientation.copy(),
            velocity_world_mps=self.velocity.copy(),
            angular_velocity_world_rps=np.zeros(3),
        )

    def step(self) -> DroneState:
        if self.current_waypoint_index >= self.total_waypoints:
            self.velocity[:] = 0.0
            self.time_s += self.control_timestep_s
            return self._state()
        target = self.trajectory[self.current_waypoint_index]
        delta = target - self.position
        distance = float(np.linalg.norm(delta))
        if distance <= self.tolerance_m:
            self.current_waypoint_index += 1
            return self.step()
        direction = delta / max(distance, 1e-12)
        travel = min(self.speed_mps * self.control_timestep_s, distance)
        self.velocity = direction * travel / self.control_timestep_s
        self.position += direction * travel
        yaw = float(np.arctan2(direction[1], direction[0]))
        self.orientation = Rotation.from_euler("z", yaw).as_quat()
        self.time_s += self.control_timestep_s
        return self._state()

    def is_complete(self) -> bool:
        return self.current_waypoint_index >= self.total_waypoints

    def close(self) -> None:
        return None


class WebotsDroneEnvironment:
    """DJI Mavic 2 Pro rigid-body/propeller adapter for Webots R2025a.

    This class must be constructed by a Webots Python controller.  The GUIDE
    MAP engine remains the mission orchestrator; every :meth:`step` advances
    Webots and returns the pose measured by its GPS/IMU/Gyro devices.
    """

    K_VERTICAL_THRUST = 68.5
    K_VERTICAL_OFFSET = 0.6
    K_VERTICAL_P = 3.0
    K_VERTICAL_D = 1.8
    K_ROLL_P = 50.0
    K_PITCH_P = 30.0
    MAX_YAW_DISTURBANCE = 0.4

    def __init__(self, config: dict[str, Any], terrain: TerrainModel):
        try:
            from controller import Supervisor
        except ImportError as exc:
            raise RuntimeError(
                "Webots后端必须由Webots启动。请运行 scripts\\start_webots.ps1，"
                "不要直接用 python -m guide_map 启动此后端。"
            ) from exc

        self.config = config
        self.terrain = terrain
        self.robot = Supervisor()
        self.self_node = self.robot.getSelf()
        if self.self_node is None:
            raise RuntimeError("Webots控制器未绑定到无人机Robot节点")

        drone_cfg = config["drone"]
        self.initial_position = resolve_initial_position(drone_cfg, terrain)
        self.initial_rpy_deg = np.asarray(drone_cfg.get("initial_rpy_deg", [0, 0, 0]), dtype=float)
        self.tolerance_m = float(drone_cfg.get("waypoint_tolerance_m", 2.0))
        self.path_lookahead_m = max(
            self.tolerance_m,
            float(drone_cfg.get("path_lookahead_m", self.tolerance_m)),
        )
        self.settle_speed_mps = float(drone_cfg.get("settle_speed_mps", 0.35))
        self.emergency_clearance_m = float(drone_cfg.get("emergency_clearance_m", 2.0))
        self.terrain_tracking_clearance_m = float(
            drone_cfg.get(
                "terrain_tracking_clearance_m",
                config.get("planner", {}).get("altitude_m", 30.0),
            )
        )
        self.max_tracking_speed_mps = float(drone_cfg.get("max_tracking_speed_mps", 8.0))
        self.forward_speed_gain = float(drone_cfg.get("forward_speed_gain", 1.5))
        self.max_forward_pitch_disturbance = float(
            drone_cfg.get("max_forward_pitch_disturbance", 2.5)
        )
        self.max_braking_pitch_disturbance = float(
            drone_cfg.get("max_braking_pitch_disturbance", 1.5)
        )
        self.pitch_disturbance_slew_per_s = max(
            float(drone_cfg.get("pitch_disturbance_slew_per_s", 2.0)), 0.1
        )
        self._pitch_disturbance = 0.0
        self.braking_deceleration_mps2 = max(
            float(drone_cfg.get("braking_deceleration_mps2", 1.2)), 0.1
        )
        self.tilt_thrust_compensation = bool(
            drone_cfg.get("tilt_thrust_compensation", True)
        )
        self.max_tilt_thrust_factor = max(
            1.0, float(drone_cfg.get("max_tilt_thrust_factor", 1.20))
        )
        self.hover_motor_velocity = float(
            drone_cfg.get("hover_motor_velocity", self.K_VERTICAL_THRUST)
        )
        self.max_vertical_reference_speed_mps = float(
            drone_cfg.get("max_vertical_reference_speed_mps", 1.5)
        )
        self.vertical_position_gain = float(
            drone_cfg.get("vertical_position_gain", self.K_VERTICAL_P)
        )
        self.vertical_damping_gain = float(
            drone_cfg.get("vertical_damping_gain", self.K_VERTICAL_D)
        )
        self.takeoff_timeout_s = float(drone_cfg.get("takeoff_timeout_s", 35.0))
        self.launch_pad_height_m = float(drone_cfg.get("launch_pad_height_m", 1.5))
        self.basic_timestep_ms = int(self.robot.getBasicTimeStep())
        requested_dt_s = 1.0 / float(drone_cfg.get("control_hz", 40.0))
        self.control_substeps = max(1, int(round(requested_dt_s * 1000.0 / self.basic_timestep_ms)))
        self.control_step_ms = self.control_substeps * self.basic_timestep_ms
        self.control_timestep_s = self.control_substeps * self.basic_timestep_ms / 1000.0

        self.imu = self.robot.getDevice("inertial unit")
        self.gps = self.robot.getDevice("gps")
        self.gyro = self.robot.getDevice("gyro")
        for device in (self.imu, self.gps, self.gyro):
            device.enable(self.basic_timestep_ms)
        try:
            self.compass = self.robot.getDevice("compass")
            self.compass.enable(self.basic_timestep_ms)
        except Exception:
            self.compass = None

        motor_names = (
            "front left propeller",
            "front right propeller",
            "rear left propeller",
            "rear right propeller",
        )
        self.motors = [self.robot.getDevice(name) for name in motor_names]
        for motor in self.motors:
            motor.setPosition(float("inf"))
            motor.setVelocity(0.0)

        self.trajectory = np.empty((0, 3), dtype=float)
        self.current_waypoint_index = 0
        self.total_waypoints = 0
        self.command_speed_mps = float(drone_cfg.get("tracking_speed_mps", 2.0))
        self.time_origin_s = float(self.robot.getTime())
        self.last_position = self.initial_position.copy()
        self.last_state_time_s = 0.0
        self.flight_failed = False
        self.failure_reason = ""
        self._last_state: DroneState | None = None
        self.altitude_setpoint_m = float(self.initial_position[2])
        self.last_motor_commands = (0.0, 0.0, 0.0, 0.0)
        self.telemetry: list[dict[str, Any]] = []
        self._control_step_count = 0
        self._last_rpy = np.zeros(3, dtype=float)

    @staticmethod
    def _replace_float_array(field, values: np.ndarray) -> None:
        """Replace a Webots MFFloat field without reloading the controller."""
        flat = np.asarray(values, dtype=float).ravel(order="C")
        current = int(field.getCount())
        shared = min(current, int(flat.size))
        for index in range(shared):
            field.setMFFloat(index, float(flat[index]))
        for index in range(current - 1, flat.size - 1, -1):
            field.removeMF(index)
        for index in range(shared, int(flat.size)):
            field.insertMFFloat(index, float(flat[index]))

    def reconfigure_scene(self, config: dict[str, Any], terrain: TerrainModel) -> None:
        """Apply a GUI terrain/config change to the live Webots physics world."""
        self.config = config
        self.terrain = terrain
        drone_cfg = config["drone"]
        self.initial_position = resolve_initial_position(drone_cfg, terrain)
        self.initial_rpy_deg = np.asarray(
            drone_cfg.get("initial_rpy_deg", [0, 0, 0]), dtype=float
        )
        self.launch_pad_height_m = float(drone_cfg.get("launch_pad_height_m", 1.5))

        terrain_node = self.robot.getFromDef("GUIDE_TERRAIN")
        elevation_grid = self.robot.getFromDef("GUIDE_DEM")
        collision_grid = self.robot.getFromDef("GUIDE_COLLISION_DEM")
        base_node = self.robot.getFromDef("GUIDE_BASE")
        base_box = self.robot.getFromDef("GUIDE_BASE_BOX")
        pad_node = self.robot.getFromDef("GUIDE_PAD")
        if any(node is None for node in (terrain_node, elevation_grid, base_node, base_box, pad_node)):
            raise RuntimeError(
                "当前Webots世界不支持在线更换地形，请关闭后重新运行启动器再试。"
            )

        dx = float(np.mean(np.diff(terrain.x_m)))
        dy = float(np.mean(np.diff(terrain.y_m)))
        x0, x1 = float(terrain.x_m[0]), float(terrain.x_m[-1])
        y0, y1 = float(terrain.y_m[0]), float(terrain.y_m[-1])
        width = float(x1 - x0 + dx)
        depth = float(y1 - y0 + dy)
        floor_z = float(np.nanmin(terrain.elevation_m)) - 8.0

        # Put dimensions/spacings and samples on the same ElevationGrid node
        # used by both rendering and collision detection.
        elevation_grid.getField("xDimension").setSFInt32(int(terrain.x_m.size))
        elevation_grid.getField("yDimension").setSFInt32(int(terrain.y_m.size))
        elevation_grid.getField("xSpacing").setSFFloat(dx)
        elevation_grid.getField("ySpacing").setSFFloat(dy)
        self._replace_float_array(
            elevation_grid.getField("height"), terrain.elevation_m
        )
        if collision_grid is not None:
            from .terrain import conservative_collision_grid

            collision_x, collision_y, collision_z, _ = conservative_collision_grid(
                terrain,
                max_points_per_axis=int(
                    config["terrain"].get("collision_points_per_axis", 21)
                ),
            )
            collision_grid.getField("xDimension").setSFInt32(int(collision_x.size))
            collision_grid.getField("yDimension").setSFInt32(int(collision_y.size))
            collision_grid.getField("xSpacing").setSFFloat(
                float(np.mean(np.diff(collision_x)))
            )
            collision_grid.getField("ySpacing").setSFFloat(
                float(np.mean(np.diff(collision_y)))
            )
            self._replace_float_array(collision_grid.getField("height"), collision_z)
        terrain_node.getField("translation").setSFVec3f([x0, y0, 0.0])
        terrain_node.resetPhysics()

        base_node.getField("translation").setSFVec3f(
            [0.5 * (x0 + x1), 0.5 * (y0 + y1), floor_z - 2.5]
        )
        base_box.getField("size").setSFVec3f([width, depth, 5.0])
        launch_ground = float(
            terrain.height_at(self.initial_position[0], self.initial_position[1])
        )
        pad_node.getField("translation").setSFVec3f(
            [
                float(self.initial_position[0]),
                float(self.initial_position[1]),
                launch_ground + 0.5 * self.launch_pad_height_m,
            ]
        )

    @staticmethod
    def _clamp(value: float, lower: float, upper: float) -> float:
        return min(max(float(value), lower), upper)

    @staticmethod
    def _axis_angle_from_rpy(rpy_deg: np.ndarray) -> list[float]:
        rotvec = Rotation.from_euler("xyz", rpy_deg, degrees=True).as_rotvec()
        angle = float(np.linalg.norm(rotvec))
        if angle < 1e-12:
            return [0.0, 0.0, 1.0, 0.0]
        axis = rotvec / angle
        return [float(axis[0]), float(axis[1]), float(axis[2]), angle]

    def _read_state(self) -> DroneState:
        timestamp_s = max(float(self.robot.getTime()) - self.time_origin_s, 0.0)
        position = np.asarray(self.gps.getValues(), dtype=float)
        if not np.all(np.isfinite(position)):
            position = np.asarray(self.self_node.getPosition(), dtype=float)
        roll, pitch, yaw = (float(value) for value in self.imu.getRollPitchYaw())
        self._last_rpy = np.asarray([roll, pitch, yaw], dtype=float)
        angular_velocity = np.asarray(self.gyro.getValues(), dtype=float)
        dt = timestamp_s - self.last_state_time_s
        if dt > 1e-9:
            velocity = (position - self.last_position) / dt
        else:
            velocity = np.zeros(3, dtype=float)
        self.last_position = position.copy()
        self.last_state_time_s = timestamp_s
        state = DroneState(
            timestamp_s=timestamp_s,
            position_world_m=position,
            orientation_world_xyzw=Rotation.from_euler("xyz", [roll, pitch, yaw]).as_quat(),
            velocity_world_mps=velocity,
            angular_velocity_world_rps=angular_velocity,
        )
        self._last_state = state
        return state

    def reset(self) -> DroneState:
        self.flight_failed = False
        self.failure_reason = ""
        self.telemetry.clear()
        self._control_step_count = 0
        self.current_waypoint_index = 0
        self._pitch_disturbance = 0.0
        launch_ground_m = self.terrain.height_at(
            float(self.initial_position[0]), float(self.initial_position[1])
        )
        launch_position = self.initial_position.copy()
        launch_position[2] = float(launch_ground_m) + self.launch_pad_height_m + 0.07
        self.self_node.getField("translation").setSFVec3f(launch_position.tolist())
        self.self_node.getField("rotation").setSFRotation(
            self._axis_angle_from_rpy(self.initial_rpy_deg)
        )
        self.self_node.resetPhysics()
        initial_motor_commands = (1.0, -1.0, -1.0, 1.0)
        for motor, initial_command in zip(self.motors, initial_motor_commands):
            # resetPhysics() also clears actuator commands.  Re-arm velocity
            # mode afterwards or the rotors remain position-controlled and the
            # airframe simply free-falls despite changing velocity numbers.
            motor.setPosition(float("inf"))
            motor.setVelocity(initial_command)
        if self.robot.step(self.control_step_ms) == -1:
            raise RuntimeError("Webots在无人机复位时结束了仿真")
        self.time_origin_s = float(self.robot.getTime())
        self.last_position = np.asarray(self.gps.getValues(), dtype=float)
        if not np.all(np.isfinite(self.last_position)):
            self.last_position = self.initial_position.copy()
        self.last_state_time_s = 0.0
        state = self._read_state()
        self.altitude_setpoint_m = float(state.position_world_m[2])

        # The official Mavic model starts on its landing gear so the rotors can
        # spin up before lift-off. Starting an unspooled rotorcraft 30 m in the
        # air produces a non-physical free-fall transient. Perform a physical
        # take-off in Webots fast mode, then expose t=0 to the experiment.
        previous_mode = int(self.robot.simulationGetMode())
        self.robot.simulationSetMode(self.robot.SIMULATION_MODE_FAST)
        takeoff_start_s = float(self.robot.getTime())
        try:
            while float(self.robot.getTime()) - takeoff_start_s < self.takeoff_timeout_s:
                commands = self._motor_commands(state, self.initial_position)
                self.last_motor_commands = commands
                for motor, command in zip(self.motors, commands):
                    motor.setVelocity(command)
                if self.robot.step(self.control_step_ms) == -1:
                    raise RuntimeError("Webots在自动起飞阶段结束了仿真")
                state = self._read_state()
                altitude_error = abs(float(state.position_world_m[2] - self.initial_position[2]))
                if altitude_error <= 1.0 and abs(float(state.velocity_world_mps[2])) <= 0.8:
                    break
            else:
                raise RuntimeError(
                    "Webots无人机未能在自动起飞时限内到达任务高度；"
                    f"末位置={state.position_world_m.tolist()}，"
                    f"末姿态deg={np.rad2deg(self._last_rpy).tolist()}，"
                    f"末速度={state.velocity_world_mps.tolist()}，"
                    f"电机={list(self.last_motor_commands)}"
                )
        finally:
            self.robot.simulationSetMode(previous_mode)

        self.time_origin_s = float(self.robot.getTime())
        self.last_position = state.position_world_m.copy()
        self.last_state_time_s = 0.0
        self.telemetry.clear()
        self._control_step_count = 0
        return self._read_state()

    def set_trajectory(self, command: TrajectoryCommand) -> None:
        self.trajectory = np.asarray(command.waypoints_m, dtype=float).reshape(-1, 3)
        self.terminal_yaw_rad = command.terminal_yaw_rad
        self.action_id = command.action_id
        self.terminal_dwell_s = float(command.terminal_dwell_s)
        self.terminal_stable_since = None
        self.action_arrived = False
        self.command_speed_mps = min(
            max(float(command.speed_mps), 0.2), self.max_tracking_speed_mps
        )
        self._safe_hold = None
        self.current_waypoint_index = 0
        self.total_waypoints = int(len(self.trajectory))

    def _target(self, state: DroneState) -> np.ndarray:
        if getattr(self, '_safe_hold', None) is not None:
            target = state.position_world_m.copy()
            target[2] = self._safe_hold['altitude_m']
            return target
        # ``trajectory`` is deliberately dense (about 1 m) because it is also
        # the terrain-clearance certificate.  Dense safety samples must not be
        # treated as individual stop points.  Track progression with the
        # tolerance, then select a look-ahead carrot by arc length.
        if self.current_waypoint_index < self.total_waypoints:
            search_stop = min(self.current_waypoint_index + 96, self.total_waypoints)
            candidates = self.trajectory[self.current_waypoint_index : search_stop]
            nearest_offset = int(
                np.argmin(np.linalg.norm(candidates - state.position_world_m, axis=1))
            )
            nearest_index = self.current_waypoint_index + nearest_offset
            nearest_distance = float(
                np.linalg.norm(self.trajectory[nearest_index] - state.position_world_m)
            )
            if nearest_distance <= 2.0 * self.tolerance_m:
                self.current_waypoint_index = nearest_index

        while self.current_waypoint_index < self.total_waypoints:
            target = self.trajectory[self.current_waypoint_index]
            distance = float(np.linalg.norm(target - state.position_world_m))
            if distance > self.tolerance_m:
                break
            self.current_waypoint_index += 1
        if self.current_waypoint_index >= self.total_waypoints:
            if getattr(self,'terminal_dwell_s',0.)>0:
                return self.trajectory[-1].copy()
            return state.position_world_m.copy()

        target_index = self.current_waypoint_index
        accumulated = float(
            np.linalg.norm(
                self.trajectory[target_index] - state.position_world_m
            )
        )
        while target_index + 1 < self.total_waypoints and accumulated < self.path_lookahead_m:
            accumulated += float(
                np.linalg.norm(
                    self.trajectory[target_index + 1] - self.trajectory[target_index]
                )
            )
            target_index += 1
        return self.trajectory[target_index]

    def request_safe_hold(self, reason: str) -> None:
        """Cancel commitment; retain rigid-body state and normal bounded damping."""
        state = self._last_state
        if state is None:
            raise RuntimeError('Cannot brake before reset')
        self._safe_hold = dict(reason=reason, start_time_s=state.timestamp_s,
                               altitude_m=max(state.position_world_m[2], self.altitude_setpoint_m))
        self.current_waypoint_index = self.total_waypoints

    def hold_status(self) -> dict:
        if getattr(self, '_safe_hold', None) is None:
            return dict(status='inactive')
        settled = (self._last_state is not None and
                   np.linalg.norm(self._last_state.velocity_world_mps) <= min(.2, self.settle_speed_mps))
        status = 'failed' if self.flight_failed else ('settled' if settled else 'braking')
        return dict(self._safe_hold, status=status)

    def _remaining_path_distance(self, state: DroneState) -> float:
        if self.current_waypoint_index >= self.total_waypoints:
            return 0.0
        first = float(
            np.linalg.norm(
                self.trajectory[self.current_waypoint_index] - state.position_world_m
            )
        )
        if self.current_waypoint_index + 1 >= self.total_waypoints:
            return first
        tail = np.diff(self.trajectory[self.current_waypoint_index :], axis=0)
        return first + float(np.linalg.norm(tail, axis=1).sum())

    def _motor_commands(self, state: DroneState, target: np.ndarray) -> tuple[float, ...]:
        roll, pitch, yaw = Rotation.from_quat(state.orientation_world_xyzw).as_euler("xyz")
        roll_rate, pitch_rate, _ = state.angular_velocity_world_rps
        delta = target - state.position_world_m
        distance_xy = float(np.linalg.norm(delta[:2]))
        at_terminal = (self.current_waypoint_index >= self.total_waypoints - 1)
        terminal_hold=getattr(self,'terminal_dwell_s',0.)>0 and at_terminal and distance_xy<2.
        desired_yaw = (getattr(self,'terminal_yaw_rad',None) if at_terminal and (distance_xy < 0.75 or terminal_hold)
                       else float(np.arctan2(delta[1], delta[0])))
        if desired_yaw is None: desired_yaw=float(yaw)
        yaw_error = (desired_yaw - yaw + np.pi) % (2.0 * np.pi) - np.pi
        yaw_disturbance = self._clamp(
            self.MAX_YAW_DISTURBANCE * yaw_error / (0.5 * np.pi),
            -self.MAX_YAW_DISTURBANCE,
            self.MAX_YAW_DISTURBANCE,
        )

        alignment = max(float(np.cos(yaw_error)), 0.0)
        forward = np.asarray([np.cos(yaw), np.sin(yaw)], dtype=float)
        forward_speed = float(np.dot(state.velocity_world_mps[:2], forward))
        remaining_path_m = self._remaining_path_distance(state)
        desired_speed = min(
            self.command_speed_mps,
            float(
                np.sqrt(
                    max(2.0 * self.braking_deceleration_mps2 * remaining_path_m, 0.0)
                )
            ),
        )
        requested_pitch_disturbance = -self._clamp(
            self.forward_speed_gain * (desired_speed - forward_speed),
            -self.max_braking_pitch_disturbance,
            self.max_forward_pitch_disturbance,
        ) * alignment
        if abs(yaw_error) > np.deg2rad(40.0) or state.timestamp_s < 2.0:
            requested_pitch_disturbance = 0.0
        roll_disturbance=0.
        if terminal_hold:
            # Track the fixed endpoint in BOTH horizontal axes while holding yaw.
            # Zero remaining route is not zero positional error after overshoot.
            desired_velocity=np.clip(.6*delta[:2],-.3,.3)
            velocity_error=desired_velocity-state.velocity_world_mps[:2]
            lateral=np.array([-np.sin(yaw),np.cos(yaw)])
            requested_pitch_disturbance=-self._clamp(self.forward_speed_gain*float(velocity_error@forward),
                -self.max_braking_pitch_disturbance,self.max_forward_pitch_disturbance)
            roll_disturbance=self._clamp(self.forward_speed_gain*float(velocity_error@lateral),
                -self.max_braking_pitch_disturbance,self.max_forward_pitch_disturbance)
        disturbance_step = self.pitch_disturbance_slew_per_s * self.control_timestep_s
        self._pitch_disturbance += self._clamp(
            requested_pitch_disturbance - self._pitch_disturbance,
            -disturbance_step,
            disturbance_step,
        )
        pitch_disturbance = self._pitch_disturbance

        roll_input = self.K_ROLL_P * self._clamp(roll, -1.0, 1.0) + roll_rate + roll_disturbance
        pitch_input = (
            self.K_PITCH_P * self._clamp(pitch, -1.0, 1.0)
            + pitch_rate
            + pitch_disturbance
        )
        # The arc-length carrot may cut a geometric corner by a few metres.
        # Query the DEM along that physically flown chord and never command an
        # altitude below the highest intervening terrain plus survey clearance.
        fractions = np.linspace(0.0, 1.0, 9)
        preview_xy = (
            state.position_world_m[None, :2]
            + fractions[:, None] * (target[None, :2] - state.position_world_m[None, :2])
        )
        preview_ground = np.asarray(
            [self.terrain.height_at(float(x), float(y)) for x, y in preview_xy],
            dtype=float,
        )
        finite_ground = preview_ground[np.isfinite(preview_ground)]
        terrain_target_m = (
            float(np.max(finite_ground)) + self.terrain_tracking_clearance_m
            if finite_ground.size
            else float(target[2])
        )
        safe_target_z_m = max(float(target[2]), terrain_target_m)
        reference_step = self.max_vertical_reference_speed_mps * self.control_timestep_s
        self.altitude_setpoint_m += self._clamp(
            safe_target_z_m - self.altitude_setpoint_m, -reference_step, reference_step
        )
        altitude_error = self._clamp(
            self.altitude_setpoint_m - state.position_world_m[2] + self.K_VERTICAL_OFFSET,
            -1.0,
            1.0,
        )
        vertical_input = (
            self.vertical_position_gain * altitude_error**3
            - self.vertical_damping_gain * float(state.velocity_world_mps[2])
        )
        thrust = self.hover_motor_velocity
        if self.tilt_thrust_compensation:
            vertical_fraction = max(float(np.cos(roll) * np.cos(pitch)), 1e-3)
            thrust *= min(1.0 / vertical_fraction, self.max_tilt_thrust_factor)
        front_left = thrust + vertical_input - yaw_disturbance + pitch_input - roll_input
        front_right = thrust + vertical_input + yaw_disturbance + pitch_input + roll_input
        rear_left = thrust + vertical_input + yaw_disturbance - pitch_input - roll_input
        rear_right = thrust + vertical_input - yaw_disturbance - pitch_input + roll_input
        return (
            self._clamp(front_left, 0.0, 576.0),
            -self._clamp(front_right, 0.0, 576.0),
            -self._clamp(rear_left, 0.0, 576.0),
            self._clamp(rear_right, 0.0, 576.0),
        )

    def step(self) -> DroneState:
        state = self._last_state or self._read_state()
        target = self._target(state)
        commands = self._motor_commands(state, target)
        self.last_motor_commands = commands
        for motor, command in zip(self.motors, commands):
            motor.setVelocity(command)
        # Webots still integrates at ``basicTimeStep`` internally. Returning
        # only once per controller period removes two unnecessary Python/C++
        # round trips at 40 Hz without coarsening collision or rigid-body
        # integration.
        if self.robot.step(self.control_step_ms) == -1:
            self.flight_failed = True
            self.failure_reason = "Webots仿真已结束"
        else:
            state = self._read_state()

        self._control_step_count += 1
        if self._control_step_count <= 10 or self._control_step_count % 10 == 0:
            self.telemetry.append(
                {
                    "step": self._control_step_count,
                    "time_s": float(state.timestamp_s),
                    "position_m": state.position_world_m.tolist(),
                    "velocity_mps": state.velocity_world_mps.tolist(),
                    "rpy_deg": np.rad2deg(self._last_rpy).tolist(),
                    "target_m": target.tolist(),
                    "motor_commands": list(self.last_motor_commands),
                    "altitude_setpoint_m": float(self.altitude_setpoint_m),
                }
            )

        ground_m = self.terrain.height_at(
            float(state.position_world_m[0]), float(state.position_world_m[1])
        )
        if np.isfinite(ground_m) and state.timestamp_s > 1.0:
            if state.position_world_m[2] - ground_m < self.emergency_clearance_m:
                self.flight_failed = True
                self.failure_reason = "无人机低于紧急地形净空"
        if not np.all(np.isfinite(state.position_world_m)):
            self.flight_failed = True
            self.failure_reason = "Webots返回了无效位姿"
        return state

    def is_complete(self) -> bool:
        if self.flight_failed or self.current_waypoint_index < self.total_waypoints:
            return False
        if self._last_state is None:
            return self.total_waypoints == 0
        if getattr(self,'terminal_dwell_s',0.)>0:
            s=self._last_state
            arrived=np.linalg.norm(s.position_world_m-self.trajectory[-1])<=self.tolerance_m
            self.action_arrived = self.action_arrived or bool(arrived)
            yaw=Rotation.from_quat(s.orientation_world_xyzw).as_euler('xyz')[2]
            desired=getattr(self,'terminal_yaw_rad',None)
            yaw_ok=desired is None or abs(np.arctan2(np.sin(yaw-desired),np.cos(yaw-desired)))<=.15
            stable=arrived and yaw_ok and np.linalg.norm(s.velocity_world_mps)<=self.settle_speed_mps
            if not stable:self.terminal_stable_since=None;return False
            if self.terminal_stable_since is None:self.terminal_stable_since=float(s.timestamp_s)
            return float(s.timestamp_s)-self.terminal_stable_since>=self.terminal_dwell_s
        return float(np.linalg.norm(self._last_state.velocity_world_mps)) <= self.settle_speed_mps

    def close(self) -> None:
        for motor in self.motors:
            motor.setVelocity(0.0)


def create_drone_environment(
    config: dict[str, Any],
    terrain: TerrainModel,
    backend_override: str | None = None,
) -> DroneEnvironment:
    backend = backend_override or str(config["drone"].get("backend", "webots"))
    if backend == "webots":
        return WebotsDroneEnvironment(config, terrain)
    if backend == "kinematic":
        return KinematicDroneEnvironment(config, terrain)
    raise ValueError(f"Unknown drone backend: {backend}")
