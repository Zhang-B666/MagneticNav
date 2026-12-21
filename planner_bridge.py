"""Configurable Python planner boundary for the web workbench."""
from __future__ import annotations

import ast
import hashlib
import json
from dataclasses import replace
import keyword
import time
from collections.abc import Mapping
from pathlib import Path

import numpy as np
from guide_map.models import TrajectoryCommand
from planner_process import ONLINE_SECONDS, ROUTE_SECONDS, PlannerProcess


PROTOCOL = 'PythonPlanner/v2'
INPUT_FIELDS = {
    'goal_m','goal_x','goal_y','start_x','start_y',
    'position_m', 'velocity_mps', 'state', 'new_samples', 'history',
    'bounds_m', 'terrain', 'terrain_height', 'remaining_budget_s', 'options',
}


def identifier(value):
    return isinstance(value, str) and value.isidentifier() and not keyword.iskeyword(value)


def check_contract(manifest, path):
    """Validate configuration and the selected entry without importing user code."""
    tree = ast.parse(Path(path).read_text(encoding='utf-8-sig'))
    protocol = manifest.get('protocol')
    class_name = manifest.get('class_name') or ''
    scope = tree.body
    if class_name:
        if not identifier(class_name):
            raise ValueError('适配器类名无效')
        selected = next((node for node in scope if isinstance(node, ast.ClassDef) and node.name == class_name), None)
        if selected is None:
            raise ValueError(f'实现文件中找不到类 {class_name}')
        scope = selected.body
    methods = {node.name for node in scope if isinstance(node, ast.FunctionDef)}
    if protocol == 'PlannerAdapter/v1':
        if not class_name or not {'reset', 'request_trajectory'} <= methods:
            raise ValueError('PlannerAdapter/v1 需要在所选类中实现 reset 和 request_trajectory')
        return dict(protocol=protocol, class_name=class_name)
    if protocol != PROTOCOL:
        raise ValueError(f'支持 {PROTOCOL} 或 PlannerAdapter/v1 契约')
    entry = manifest.get('entry_point', 'plan')
    if not identifier(entry) or entry not in methods:
        raise ValueError(f'在所选入口找不到同步 Python 函数 {entry}')
    arguments = manifest.get('arguments')
    if arguments is not None and (
        not isinstance(arguments, dict)
        or any(not identifier(key) or not isinstance(value, str) or value not in INPUT_FIELDS
               for key, value in arguments.items())
    ):
        raise ValueError('arguments 需将 Python 参数名映射到已支持的输入字段')
    frame = manifest.get('output_frame', 'ENU')
    if frame not in ('ENU', 'NED', 'AGL'):
        raise ValueError('输出坐标需为 ENU、NED 或 AGL')
    output_key = manifest.get('output_key', '')
    if not isinstance(output_key, str) or (output_key and not all(identifier(part) for part in output_key.split('.'))):
        raise ValueError('航点字段需为字段名或点分路径，例如 path.points')
    mode = manifest.get('mode', 'route')
    if mode not in ('route', 'online'):
        raise ValueError('规划模式需为 route 或 online')
    options = manifest.get('options', {})
    if not isinstance(options, dict):
        raise ValueError('options 需为 JSON 对象')
    return dict(protocol=protocol, class_name=class_name, entry_point=entry, arguments=arguments,
                output_frame=frame, output_key=output_key, mode=mode, options=options)


def load_external(info, config, terrain):
    # Validate and run the exact same bytes. No second import from a mutable path.
    raw = Path(info['path']).read_bytes()
    if info.get('sha256') and hashlib.sha256(raw).hexdigest() != info['sha256']:
        raise ValueError('算法文件已变更')
    if info['protocol'] == 'Waypoints/v1':
        return StoredRoute(json.loads(raw), info, config, terrain)
    if info['protocol'] not in (PROTOCOL, 'PlannerAdapter/v1'):
        raise ValueError('不支持的外部规划器契约')
    return ExternalPlanner(raw, info, config, terrain)


class MeasuredLegacyPlanner:
    """Retain the public v1 adapter surface and mask ideal forward-field vectors."""
    def __init__(self, adapter):
        self.adapter = adapter

    def __getattr__(self, name):
        return getattr(self.adapter, name)

    def request_trajectory(self, planner_input):
        def measured(samples):
            return tuple(s if s.b_anomaly_world_nt is None else replace(s, b_anomaly_world_nt=None)
                         for s in samples)
        return self.adapter.request_trajectory(replace(
            planner_input, new_samples=measured(planner_input.new_samples),
            history_view=measured(planner_input.history_view)))


def observation(sample):
    # Supply only measurements the platform has delivered up to this call.
    return dict(timestamp_s=float(sample.timestamp_s), sensor_id=sample.sensor_id,
                position_m=sample.position_world_m.copy(), orientation_xyzw=sample.orientation_world_xyzw.copy(),
                b_total_sensor_nt=sample.b_total_sensor_nt.copy(),
                tmi_anomaly_nt=float(sample.tmi_anomaly_nt), tmi_total_nt=float(sample.tmi_total_nt),
                valid=bool(sample.valid), quality_flags=sample.quality_flags)


class PythonPlanner:
    def __init__(self, module, info, speed, clearance, terrain):
        self.grid_class = getattr(module,info['class_name']) if info.get('grid_adapter') else None
        self.target = getattr(module, info['class_name'])() if info['class_name'] and not self.grid_class else module
        if not self.grid_class:
            self.plan = getattr(self.target, info['entry_point'])
        self.info = info
        self.speed = speed
        self.clearance = clearance
        self.terrain = terrain
        self.manages_mission_segments = info['mode'] == 'online'
        self.mission_complete = False

    def reset(self, context):
        self.bounds = tuple(context.flight_bounds_m)
        self.mission_complete = False
        if self.info['class_name'] and hasattr(self.target, 'reset'):
            self.target.reset(dict(bounds_m=self.bounds, coordinate_frame='ENU'))

    def close(self):
        if self.info['class_name'] and hasattr(self.target, 'close'):
            self.target.close()

    def request_trajectory(self, planner_input):
        drone = planner_input.current_state
        start=drone.position_world_m
        opts=self.info['options']
        def goal():
            v=np.asarray(opts.get('goal_m',[]),dtype=float)
            if v.shape not in ((2,),(3,)) or not np.isfinite(v).all():
                raise ValueError('算法需要以米为单位的目标位置 goal_m')
            if not (self.bounds[0]<=v[0]<=self.bounds[1] and self.bounds[2]<=v[1]<=self.bounds[3]):
                raise ValueError('目标位置超出当前测区，请重新设置')
            return v
        if self.grid_class:
            # Build perimeter obstacles only. The 2D path follows DEM clearance at conversion.
            x0,x1,y0,y1,*_=self.bounds
            spacing=float(opts.get('resolution_m',5))
            if not 0.5<=spacing<=100 or max(x1-x0,y1-y0)/spacing>128:
                raise ValueError('网格过细或无效，请增大分辨率，每轴最多 128 格')
            xs=np.linspace(x0,x1,int(np.ceil((x1-x0)/spacing))+1)
            ys=np.linspace(y0,y1,int(np.ceil((y1-y0)/spacing))+1)
            ox=list(xs)*2+[x0]*len(ys)+[x1]*len(ys)
            oy=[y0]*len(xs)+[y1]*len(xs)+list(ys)*2
            target=goal()[:2]
            planner=self.grid_class(ox,oy,spacing,spacing*.75)
            result=getattr(planner,self.info['entry_point'])(*start[:2],*target)
            xy=np.column_stack(result)
            if len(xy)<2:raise ValueError('网格规划未找到有效航线，请调整起点、目标或网格间距')
            if np.linalg.norm(xy[-1]-start[:2])<np.linalg.norm(xy[0]-start[:2]):xy=xy[::-1]
            if np.linalg.norm(xy[-1]-target)>spacing*1.5:raise ValueError('路径未抵达目标')
            return self.command(xy)
        sources = {
            'goal_m': goal, 'goal_x': lambda: float(goal()[0]), 'goal_y': lambda: float(goal()[1]),
            'start_x': lambda: float(start[0]), 'start_y': lambda: float(start[1]),
            'position_m': lambda: drone.position_world_m.copy(),
            'velocity_mps': lambda: drone.velocity_world_mps.copy(),
            'state': lambda: dict(timestamp_s=float(drone.timestamp_s), position_m=drone.position_world_m.copy(),
                                  velocity_mps=drone.velocity_world_mps.copy(), orientation_xyzw=drone.orientation_world_xyzw.copy(),
                                  angular_velocity_rps=drone.angular_velocity_world_rps.copy()),
            'new_samples': lambda: [observation(sample) for sample in planner_input.new_samples],
            'history': lambda: [observation(sample) for sample in planner_input.history_view],
            'bounds_m': lambda: self.bounds,
            'terrain': lambda: dict(x_m=self.terrain.x_m.copy(), y_m=self.terrain.y_m.copy(),
                                    elevation_m=self.terrain.elevation_m.copy()),
            'terrain_height': lambda: self.terrain.height_at,
            'remaining_budget_s': lambda: planner_input.remaining_budget_s,
            'options': lambda: self.info['options'].copy(),
        }
        arguments = self.info['arguments']
        if arguments is None:
            request = {name: supply() for name, supply in sources.items() if not name.startswith('goal') or 'goal_m' in opts}
            request['coordinate_frame'] = 'ENU'
            result = self.plan(request)
        else:
            result = self.plan(**{name: sources[source]() for name, source in arguments.items()})
        if self.info.get('options',{}).get('return_xy_columns'):
            result=np.column_stack(result)
        return self.command(result)

    def unpack(self, result):
        """Extract only the declared route, never serialize a plugin-defined object."""
        def field(value, name, default=None):
            return value.get(name, default) if isinstance(value, Mapping) else getattr(value, name, default)

        done = field(result, 'done', False)
        if not isinstance(done, (bool, np.bool_)):
            raise ValueError('规划器返回的 done 必须为布尔值')
        if done:
            return dict(done=True)
        path = result
        output_key = self.info['output_key']
        if output_key:
            for key in output_key.split('.'):
                path = field(path, key)
        else:
            for key in ('waypoints', 'waypoints_m', 'path'):
                value = field(result, key)
                if value is not None:
                    path = value
                    break
        try:
            points = np.asarray(path, dtype=float)
        except (TypeError, ValueError) as error:
            raise ValueError('规划器需返回数值航点，或在契约中指定对应的航点字段') from error
        if points.ndim == 1:
            points = points.reshape(1, -1)
        if points.ndim != 2 or not len(points) or points.shape[1] not in (2, 3) or not np.isfinite(points).all():
            raise ValueError('规划器需返回非空且有限的 N×2 或 N×3 航点；结束任务请返回 done=true')
        if len(points) > 20000:
            raise ValueError('单次规划最多返回 20000 个航点')
        speed = float(field(result, 'speed_mps', self.speed))
        if not .1 <= speed <= 8:
            raise ValueError('规划器返回的速度需在 0.1–8 m/s 之间')
        return dict(waypoints=points, speed_mps=speed)

    def command(self, result):
        route = self.unpack(result)
        if route.get('done'):
            self.mission_complete = True
            return TrajectoryCommand(np.empty((0, 3)), speed_mps=self.speed)
        points = route['waypoints']
        frame = self.info['output_frame']
        if frame == 'NED':
            points = points[:, [1, 0, 2]] * [1, 1, -1] if points.shape[1] == 3 else points[:, [1, 0]]
        x0, x1, y0, y1, z0, z1 = self.bounds
        x, y = points[:, 0], points[:, 1]
        if np.any((x < x0) | (x > x1) | (y < y0) | (y > y1)):
            raise ValueError('规划器返回的航点超出水平飞行边界')
        ground = np.array([self.terrain.height_at(east, north) for east, north in zip(x, y)])
        if points.shape[1] == 2:
            altitude = ground + self.clearance
        else:
            altitude = points[:, 2] + ground if frame == 'AGL' else points[:, 2]
        if np.any(~np.isfinite(ground) | (altitude < ground) | (altitude < z0) | (altitude > z1)):
            raise ValueError('规划器返回的航点超出 DEM 或高度边界，或位于地面以下')
        return TrajectoryCommand(np.column_stack((x, y, altitude)), speed_mps=route['speed_mps'])


def _finite(value):
    return float(value) if np.isfinite(value) else None


def _sample(sample):
    # Explicit allowlist. Never send b_anomaly_world_nt, source paths, or the field.
    return [float(sample.timestamp_s), sample.sensor_id, sample.frame_id,
            sample.position_world_m.tolist(), sample.orientation_world_xyzw.tolist(),
            [_finite(v) for v in sample.b_total_sensor_nt], _finite(sample.tmi_anomaly_nt),
            bool(sample.valid), _finite(sample.tmi_total_nt), sample.quality_flags,
            None if sample.covariance_t2 is None else sample.covariance_t2.tolist()]


class ExternalPlanner(PythonPlanner):
    """Only this proxy lives inside the scientific worker."""
    def __init__(self, raw, info, config, terrain):
        self.legacy = info['protocol'] == 'PlannerAdapter/v1'
        self.online = self.legacy or info.get('mode') == 'online'
        self.info = dict(output_frame=info.get('output_frame', 'ENU'), output_key='')
        self.terrain = terrain
        self.speed = config['planner']['speed_mps']
        self.clearance = config['drone']['terrain_tracking_clearance_m']
        self.history = ()
        self.wait_since = None
        keys = ('protocol', 'class_name', 'entry_point', 'grid_adapter', 'mode', 'options',
                'arguments', 'output_frame', 'output_key')
        public = {k: info[k] for k in keys if k in info}
        settings = {k: config['planner'][k] for k in
                    ('provider', 'altitude_m', 'speed_mps', 'x_limits_m', 'y_limits_m', 'y_lines_m')
                    if k in config['planner']}
        grid = {k: getattr(terrain, k).tolist() for k in ('x_m', 'y_m', 'elevation_m')
                if hasattr(terrain, k)}
        initial = dict(source=raw.decode('utf-8-sig'), info=public, settings=settings,
                       clearance=self.clearance, terrain=grid)
        self.runner = PlannerProcess(max(1, int(config.get('_fleet_count', 1))), config.get('_web_run_dir'))
        initial['memory'] = self.runner.memory
        self._status(self.runner.call('load', initial, ROUTE_SECONDS))

    def _status(self, reply):
        self.manages_mission_segments = bool(reply.get('managed'))
        self.planning_pending = bool(reply.get('pending'))
        self.mission_complete = bool(reply.get('complete'))

    def reset(self, context):
        self.bounds = tuple(map(float, context.flight_bounds_m))
        self.history = ()
        self.wait_since = None
        self._status(self.runner.call('reset', self.bounds, ONLINE_SECONDS))

    def request_trajectory(self, planner_input):
        try:
            state = planner_input.current_state
            drone = {k: getattr(state, k).tolist() for k in
                     ('position_world_m', 'orientation_world_xyzw', 'velocity_world_mps',
                      'angular_velocity_world_rps') if hasattr(state, k)}
            drone['timestamp_s'] = float(getattr(state, 'timestamp_s', 0.))
            # Send only appended measurements if the engine retained the same prefix.
            history = tuple(getattr(planner_input, 'history_view', ()))
            n = next((i for i, (a, b) in enumerate(zip(history, self.history)) if a is not b),
                     min(len(history), len(self.history)))
            request = dict(state=drone, budget=getattr(planner_input, 'remaining_budget_s', None),
                           new=[_sample(s) for s in planner_input.new_samples],
                           keep=n, history=[_sample(s) for s in history[n:]])
            reply = self.runner.call('plan', request, ONLINE_SECONDS if self.online else ROUTE_SECONDS)
            self.history = history
            self._status(reply)
            if self.planning_pending:
                self.wait_since = self.wait_since or time.monotonic()
                if time.monotonic() - self.wait_since > ROUTE_SECONDS:
                    raise TimeoutError('PLANNER_TIMEOUT · 外部规划器长时间未返回航段')
            else:
                self.wait_since = None
            # Recheck shape, finite values, speed, frame and terrain in the parent.
            route = reply['route']
            if self.legacy and (self.mission_complete or self.planning_pending) and not route['waypoints']:
                return TrajectoryCommand(np.empty((0, 3)), speed_mps=self.speed)
            command = self.command(route)
            if self.legacy:
                fields = ('terminal_dwell_s', 'terminal_yaw_rad', 'valid_until_s', 'action_id', 'terminal_policy')
                extras = {k: reply['terminal'][k] for k in fields if k in reply['terminal']}
                for key in ('terminal_dwell_s', 'terminal_yaw_rad', 'valid_until_s'):
                    if extras.get(key) is not None and not np.isfinite(extras[key]):
                        raise ValueError('规划器返回无效的航段控制参数')
                command = replace(command, **extras)
            return command
        except BaseException:
            self.runner.stop()
            raise

    def close(self):
        if self.runner.proc is not None:
            try:
                self.runner.call('close', None, 1)
            except (OSError, ValueError, RuntimeError):
                # An unresponsive cleanup must not erase a completed flight.
                pass
            finally:
                self.runner.stop()


class StoredRoute(PythonPlanner):
    def __init__(self,points,info,config,terrain):
        self.points=points
        self.info=dict(info,class_name='')
        self.speed=config['planner']['speed_mps']
        self.clearance=config['drone']['terrain_tracking_clearance_m']
        self.terrain=terrain
        self.manages_mission_segments=False
        self.mission_complete=False

    def request_trajectory(self,planner_input):
        return self.command(self.points)
