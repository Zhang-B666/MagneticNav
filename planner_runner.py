"""Private JSON pipe endpoint for a single trusted external Python planner.

Only the worker starts this file. No uploaded path, private config or secret is
needed here. Audit hooks guard ordinary Python I/O, not arbitrary native code.
"""
import os
from pathlib import Path
import sys

if __name__ == '__main__':
    root = Path(__file__).resolve().parent
    engine = root.parent / 'SECON_GGIPP_20261029/simulation-platform/platform/engine/src'
    sys.path[:0] = [str(root), str(engine)]

import json
from types import ModuleType, SimpleNamespace
import numpy as np
from guide_map.models import DroneState, MagneticSample, TerrainModel
from guide_map.planning import PlannerContext, PlannerInput
from planner_bridge import MeasuredLegacyPlanner, PythonPlanner
from planner_process import MAX_REQUEST


def guard_io():
    """Deny common accidental access to workspace files and external services."""
    scratch = Path.cwd().resolve()
    runtime = Path(sys.executable).resolve().parent if os.name == 'nt' else Path(sys.prefix).resolve()
    blocked = ('socket.', 'subprocess.', 'ctypes.', 'winreg.', 'os.spawn', 'os.exec',
               'os.startfile', 'os.system', 'os.kill', 'os.fork', 'os.posix_spawn',
               'os.link', 'os.symlink', 'os.rename', 'os.chdir', 'os.chmod', 'os.truncate',
               'os.putenv', 'os.unsetenv', 'os.add_dll_directory', 'sqlite3.connect')

    def audit(event, args):
        if event.startswith(blocked):
            raise PermissionError(f'外部规划器禁止网络、系统命令或原生接口调用（{event}）')
        if event not in ('open', 'os.remove', 'os.rmdir', 'os.mkdir', 'os.listdir', 'os.scandir'):
            return
        raw = args[0]
        if isinstance(raw, int):
            return
        path = Path(os.fsdecode(raw or '.')).resolve()
        if path.is_relative_to(scratch) or path == Path(os.devnull).resolve():
            return
        if event in ('open', 'os.listdir', 'os.scandir') and path.is_relative_to(runtime):
            if event != 'open' or not args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
                return
        raise PermissionError('外部规划器不能读取项目资料或操作临时目录以外的文件')

    sys.addaudithook(audit)


class RawPlanner(PythonPlanner):
    # Convert coordinates and check terrain once, in the parent.
    def command(self, result):
        return self.unpack(result)


def load(data):
    if os.name == 'posix':
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (data['memory'], data['memory']))
    # Many grid examples import pyplot even with show_animation=False. The
    # installed Agg backend consults the Windows font registry during import.
    # Initialize that known dependency before blocking registry access.
    if 'matplotlib' in data['source']:
        try:
            import matplotlib.pyplot
        except ImportError:
            pass
    guard_io()
    info = data['info']
    grid = {k: np.asarray(v, dtype=float) for k, v in data['terrain'].items()}
    terrain = TerrainModel(source_name='DEM', **grid) if grid else None
    module = ModuleType('user_planner_adapter')
    module.__file__ = '<planner>'
    sys.modules[module.__name__] = module
    exec(compile(data['source'], module.__file__, 'exec', dont_inherit=True), module.__dict__)
    if hasattr(module, 'show_animation'):
        module.show_animation = False
    if info['protocol'] == 'PlannerAdapter/v1':
        adapter = getattr(module, info['class_name'])(config=data['settings'], terrain=terrain)
        return MeasuredLegacyPlanner(adapter)
    return RawPlanner(module, info, data['settings']['speed_mps'], data['clearance'], terrain)


def sample(row):
    time, sensor, frame, position, orientation, measured, anomaly, valid, total, flags, cov = row
    return MagneticSample(
        timestamp_s=time, sensor_id=sensor, frame_id=frame,
        position_world_m=np.asarray(position, dtype=float),
        orientation_world_xyzw=np.asarray(orientation, dtype=float),
        b_anomaly_world_nt=None, b_total_sensor_nt=np.asarray(measured, dtype=float),
        tmi_anomaly_nt=np.nan if anomaly is None else anomaly, valid=valid,
        tmi_total_nt=np.nan if total is None else total, quality_flags=tuple(flags),
        covariance_t2=None if cov is None else np.asarray(cov, dtype=float))


def plan(planner, history, args):
    state = {k: v if k == 'timestamp_s' else np.asarray(v, dtype=float)
             for k, v in args['state'].items()}
    drone = DroneState(**state) if len(state) == 5 else SimpleNamespace(**state)
    del history[args['keep']:]
    history.extend(sample(row) for row in args['history'])
    result = planner.request_trajectory(PlannerInput(
        drone, tuple(sample(row) for row in args['new']), tuple(history), args['budget']))
    if isinstance(planner, RawPlanner):
        return dict(route=result)
    return dict(route=dict(waypoints=np.asarray(result.waypoints_m, dtype=float),
                           speed_mps=float(result.speed_mps)),
                terminal={k: getattr(result, k) for k in (
                    'action_id', 'terminal_policy', 'terminal_dwell_s', 'terminal_yaw_rad',
                    'valid_until_s') if hasattr(result, k)})


def main():
    # Keep stdout, native printf and accidental print() calls out of the protocol.
    output = os.fdopen(os.dup(1), 'wb', buffering=0)
    os.dup2(2, 1)
    sys.argv = ['<planner>']
    history = []
    planner = None
    while line := sys.stdin.buffer.readline(MAX_REQUEST + 1):
        try:
            phase, args = json.loads(line)
            reply = {}
            if phase == 'load' and planner is None:
                planner = load(args)
            elif phase == 'reset':
                history.clear()
                planner.reset(PlannerContext(tuple(args)))
            elif phase == 'plan':
                reply = plan(planner, history, args)
            elif phase == 'close':
                if hasattr(planner, 'close'):
                    planner.close()
                output.write(b'{}\n')
                return
            else:
                raise ValueError('无效的外部规划器调用')
            reply.update(managed=bool(getattr(planner, 'manages_mission_segments', False)),
                         pending=bool(getattr(planner, 'planning_pending', False)),
                         complete=bool(getattr(planner, 'mission_complete', False)))
            frame = json.dumps(reply, allow_nan=False, separators=(',', ':'),
                               default=lambda v: v.tolist()).encode('utf-8')
        except BaseException as error:
            code = ('PLANNER_ACCESS' if isinstance(error, PermissionError) else
                    'PLANNER_MEMORY' if isinstance(error, MemoryError) else 'PLANNER_ERROR')
            output.write(json.dumps(dict(error=f'{code} · {type(error).__name__} · {str(error)[:240]}')).encode() + b'\n')
            return
        output.write(frame + b'\n')


if __name__ == '__main__':
    main()
