"""Exercise only synthetic, local planner code. No server or personal workspace."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT.parent/'SECON_GGIPP_20261029/simulation-platform/platform/engine/src')]
import numpy as np
from guide_map.models import DroneState, MagneticSample, TerrainModel
from guide_map.planning import PlannerContext, PlannerInput
from planner_bridge import check_contract, load_external
from planner_process import ONLINE_SECONDS, MEMORY_POOL


def verify(folder):
    info = dict(passed=[], cases={})
    marker = folder/'field.npz'
    marker.write_text('synthetic-private', encoding='ascii')
    os.environ['AEROMAG_WORKSPACE'] = str(folder)
    os.environ['GITHUB_TOKEN'] = 'synthetic-only'
    terrain = TerrainModel(np.arange(-50., 51), np.arange(-50., 51), np.full((101, 101), 5.),
                           'synthetic', source_path=marker, metadata={'secret': True})
    config = dict(planner={'speed_mps': 3, 'file': str(marker)}, _fleet_count=8,
                  drone=dict(terrain_tracking_clearance_m=15), _field_path=str(marker))
    state = DroneState(1., np.array([0., 0., 20.]), np.array([0., 0., 0., 1.]),
                       np.zeros(3), np.zeros(3))
    context = PlannerContext((-50., 50., -50., 50., 0., 100.))

    def reading(ts):
        return MagneticSample(ts, 'uav_1', 'survey', state.position_world_m,
                              state.orientation_world_xyzw, np.full(3, 12345.),
                              np.array([1., 2., 3.]), -1.25, True)

    first, second, third = (reading(ts) for ts in (.1, .2, .3))
    request = PlannerInput(state, (first,), (first,), 30.)

    def create(source, **options):
        path = folder/'test.py'
        path.write_text(source, encoding='utf8')
        contract = check_contract(dict(protocol='PythonPlanner/v2', mode='online') | options, path)
        contract.update(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        planner = load_external(contract, config, terrain)
        assert planner.runner.memory == MEMORY_POOL // 8
        planner.reset(context)
        return planner

    def stop(planner, proc, scratch):
        planner.close()
        assert proc.poll() is not None
        assert not scratch.exists()

    source = """
import os, sys
import numpy as np
from scipy.spatial import KDTree
class Online:
    def reset(self, context):
        self.n = 0
        assert context['coordinate_frame'] == 'ENU'
        assert 'GITHUB_TOKEN' not in os.environ and 'AEROMAG_WORKSPACE' not in os.environ
        assert os.getpid() != PARENT_PID
        with open('scratch.txt', 'w') as file:
            file.write('temp')
    def plan(self, request):
        self.n += 1
        print('stdout from trusted plugin')
        assert request['terrain_height'](0,0) == 5.
        assert 'metadata' not in request['terrain']
        assert len(request['new_samples']) == 1
        assert len(request['history']) == self.n
        assert [s['timestamp_s'] for s in request['history']] == [[.1],[.1,.3],[.1,.2,.3]][self.n-1]
        for obs in request['history']:
            assert obs['tmi_anomaly_nt'] == -1.25 and np.isnan(obs['tmi_total_nt'])
            assert not any(name.startswith('b_anomaly') for name in obs)
        if self.n == 3:
            return {'done': True}
        return {'points': {'path': np.array([[self.n, 1, 7]])}, 'speed_mps': 2}
""".replace('PARENT_PID', str(os.getpid()))
    planner = create(source, class_name='Online', output_frame='AGL', output_key='points.path')
    proc, scratch = planner.runner.proc, Path(planner.runner.temp.name)
    try:
        assert planner.manages_mission_segments
        assert planner.request_trajectory(request).waypoints_m.tolist() == [[1, 1, 12]]
        assert planner.request_trajectory(PlannerInput(state, (third,), (first, third))).waypoints_m.tolist() == [[2, 1, 12]]
        result = planner.request_trajectory(PlannerInput(state, (second,), (first, second, third)))
        assert not len(result.waypoints_m) and planner.mission_complete
    finally:
        stop(planner, proc, scratch)
    info['passed'].append('stateful_online_v2')
    legacy = """
from guide_map.models import TrajectoryCommand
import numpy as np
class Adapter:
    def __init__(self, config, terrain):
        assert 'file' not in config
        assert terrain.source_path is None and not terrain.metadata
    def reset(self, context):
        assert context.flight_bounds_m[1] == 50
    def request_trajectory(self, observation):
        assert observation.new_samples[0].b_anomaly_world_nt is None
        assert observation.history_view[0].b_anomaly_world_nt is None
        return TrajectoryCommand(np.array([[1, 2, 25]]), 4, action_id='segment', terminal_dwell_s=1.5)
"""
    planner = create(legacy, class_name='Adapter', protocol='PlannerAdapter/v1')
    proc, scratch = planner.runner.proc, Path(planner.runner.temp.name)
    try:
        command = planner.request_trajectory(request)
        assert command.action_id == 'segment' and command.terminal_dwell_s == 1.5
        assert command.waypoints_m.tolist() == [[1, 2, 25]] and command.speed_mps == 4
        assert np.all(first.b_anomaly_world_nt == 12345.)
    finally:
        stop(planner, proc, scratch)
    info['passed'].append('legacy_v1')

    def expect_failure(name, code, message):
        planner = create('def plan(request):\n    ' + code)
        proc, scratch = planner.runner.proc, Path(planner.runner.temp.name)
        start = time.monotonic()
        try:
            planner.request_trajectory(request)
        except (TimeoutError, ValueError, RuntimeError) as exc:
            elapsed = time.monotonic() - start
            assert message in str(exc), (name, exc)
            assert proc.poll() is not None and not scratch.exists()
            info['cases'][name] = dict(diagnostic=message, elapsed_s=round(elapsed, 3))
            if name == 'timeout':
                assert ONLINE_SECONDS <= elapsed < ONLINE_SECONDS + 2
        else:
            raise AssertionError(name + ' should have failed')
        finally:
            stop(planner, proc, scratch)
        info['passed'].append(name)

    expect_failure('read_outside', f'open({str(marker)!r}).read()', 'PLANNER_ACCESS')
    expect_failure('write_outside', f"open({str(marker)!r}, 'w')", 'PLANNER_ACCESS')
    expect_failure('socket', 'import socket; socket.socket()', 'PLANNER_ACCESS')
    expect_failure('spawn', "import subprocess; subprocess.Popen(['unused'])", 'PLANNER_ACCESS')
    expect_failure('bounds', 'return [[51, 0]]', '超出水平飞行边界')
    expect_failure('nonfinite', "return [[float('nan'), 0]]", '非空且有限')
    expect_failure('timeout', 'while True: pass', 'PLANNER_TIMEOUT')
    if os.name == 'nt':
        expect_failure('memory', 'bytearray(300 * 1024 * 1024)', 'PLANNER_MEMORY')
    assert marker.read_text(encoding='ascii') == 'synthetic-private'
    planner = create('def plan(request): return [[10, 20]]', mode='route')
    proc, scratch = planner.runner.proc, Path(planner.runner.temp.name)
    try:
        assert planner.request_trajectory(request).waypoints_m.tolist() == [[10, 20, 20]]
    finally:
        stop(planner, proc, scratch)
    info['passed'].append('route_after_faults')
    example=(ROOT/'dist/terrain_route_example.py').read_text(encoding='utf8')
    distances=[]
    for name in ['astar','dijkstra']:
        planner=create(example,mode='route',entry_point=name,options=dict(goal_m=[30., 25.]),
                       arguments={key:key for key in ['position_m','goal_m','bounds_m','terrain_height']})
        proc, scratch = planner.runner.proc, Path(planner.runner.temp.name)
        try:
            route=planner.request_trajectory(request).waypoints_m
            assert len(route)>1 and np.allclose(route[-1], [30.,25.,20.])
            path=np.vstack((state.position_world_m,route))
            distances.append(float(np.linalg.norm(np.diff(path,axis=0),axis=1).sum()))
        finally:
            stop(planner,proc,scratch)
        info['passed'].append(name+'_route')
    assert np.isclose(*distances)
    info['flat_route_lengths_m']=distances
    return info


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='r21-check-planner-') as temp:
        print(json.dumps(verify(Path(temp)), ensure_ascii=False, indent=2))
