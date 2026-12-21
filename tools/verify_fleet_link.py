"""R21 isolated channel and real worker checks. Use delivery Python, optionally --webots."""
import base64
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='2', MKL_NUM_THREADS='2', NUMBA_NUM_THREADS='2')
import numpy as np
import yaml
from fleet_link import ObservationChannel, PartitionPlanner, settings


def unit_checks(root):
    for bad in [None, 0, dict(enabled=1), dict(loss_pct=101), dict(delay_ms=-1),
                dict(seed=True), dict(seed=1.2), dict(range_m=float('nan')), dict(range_m='1')]:
        try:
            settings(bad)
        except ValueError:
            continue
        raise AssertionError(bad)
    def plane(i):
        p = [float(i), 0., 4.]
        return SimpleNamespace(simulation_time_s=0., drone_state=SimpleNamespace(position_world_m=p),
            terrain=SimpleNamespace(x_m=[0, 5], y_m=[-1, 1]),
            samples=[SimpleNamespace(valid=flag!='invalid', quality_flags=(flag,), sensor_id=f'p{i}',
                       position_world_m=p, tmi_anomaly_nt=3., tmi_total_nt=50003., timestamp_s=0.)
                     for flag in ('ok', 'SATURATED', 'invalid')])
    planes = [plane(i) for i in range(3)]
    cfg = dict(_communication=dict(enabled=True, range_m=1, delay_ms=150, loss_pct=0))
    with ObservationChannel(root, cfg, 3) as ch:
        ch.advance(planes)
        for p in planes:
            p.simulation_time_s = .149
        ch.advance(planes)
        assert ch.status(planes)['communication']['pending'] == 4 and ch.delivered == 0
        for p in planes:
            p.simulation_time_s = .15
        ch.advance(planes)
        ch.advance(planes)
        assert ch.received == [1, 2, 1] and ch.attempted == 6 and ch.out_of_range == 2
        assert ch.status(planes)['leader_observation_map']['accepted'] == 2
    # Same horizontal positions, different altitudes. The first link now fails
    # its range test and only the opposite direction between 2 and 3 remains.
    planes[0].drone_state.position_world_m = [0., 0., 6.]
    with ObservationChannel(root, cfg, 3) as ch:
        ch.advance(planes)
        assert ch.out_of_range == 4
    print('PASS settings, saturation, invalid readings, 3-D range, delay and duplicate suppression', flush=True)


def fixture(server, root):
    x = np.linspace(-60, 60, 41)
    xx, yy = np.meshgrid(x, x)
    z = 2*np.sin(xx/20)*np.cos(yy/17)
    path = root/'ridge.npz'
    np.savez(path, x_m=x, y_m=x, elevation_m=z, source_name='R21 synthetic ridge')
    key = 'asset_100000000001'
    terrain = server.load_terrain(dict(terrain=dict(provider='npz',path=str(path))))
    server.write_json(root/'assets'/(key+'.json'), dict(id=key, name='R21 test', kind='terrain',
        provider='npz', path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        preview=server.terrain_view(terrain)))
    server.seed_physics_example()
    raw = (ROOT/'docs/机型预设/四旋翼物理试飞示例.json').read_bytes()
    craft = 'asset_'+hashlib.sha256(raw).hexdigest()[:12]
    return dict(terrain_asset=key, vehicle_asset=craft, planner='fixed_lawnmower', control_version='velocity_v2',
        backend='kinematic', workbench=10, aircraft_count=2, survey_lines=4, ore_bodies=server.BASE['ore_bodies'],
        drone=dict(tracking_speed_mps=8., terrain_tracking_clearance_m=20., initial_position_enu_m=[0.,0.,22.]))


def verify_worker(root):
    import server
    import forward_scene
    import workbench_library
    import world_collision
    draft = fixture(server, root)
    cfg, geo, terrain = server.validate(draft)
    field = forward_scene.prepare(root, cfg, geo, terrain)
    print('PASS independent synthetic terrain and frozen forward volume', field['key'], flush=True)
    report = dict(fixture='120 m x 120 m synthetic ridge, 41 x 41 nodes',field_key=field['key'],
                  max_steps=80,results={})
    from guide_map.planning import PlannerInput
    channel = ObservationChannel(root, {'_web_external_planner':{'mode':'online'}}, 2)
    unused = dict(mode='online',arguments={'pos':'position_m'})
    assert not ObservationChannel(root, dict(_web_external_planner=unused), 2).online
    delegate = SimpleNamespace(request_trajectory=lambda x:x)
    planner = PartitionPlanner(delegate,channel,0,[0,1,0,1],None)
    old, new, remote = [SimpleNamespace(timestamp_s=t) for t in (0., .3, .1)]
    first = planner.request_trajectory(PlannerInput(None,(old,),(old,)))
    assert first.history_view == (old,)
    channel.inboxes[0].append(remote)
    second = planner.request_trajectory(PlannerInput(None,(new,),(old,new)))
    assert second.new_samples == (remote,new) and second.history_view == (old,remote,new)
    third = planner.request_trajectory(PlannerInput(None,(),(old,new)))
    assert third.new_samples == () and third.history_view == second.history_view
    assert channel.submitted == [1,0]

    def run(label, communication, expect_rejection=False, **overrides):
        d = dict(draft, communication=communication, **overrides)
        cfg, geo, terrain = server.validate(d)
        folder = root/'runs'/label
        folder.mkdir()
        src = forward_scene.check(root, cfg, geo, terrain, field['key'])
        shutil.copyfile(src, folder/'field.npz')
        world_collision.freeze(cfg, folder)
        cfg['geology']['source'] = str(folder/'geology.yaml')
        (folder/'geology.yaml').write_text(yaml.safe_dump(geo, allow_unicode=True), encoding='utf8')
        cfg.update(_web_run_dir=str(folder), _web_backend=d['backend'])
        cfg['drone'].update(max_steps=80, backend=d['backend'])
        path = folder/'scenario.yaml'
        path.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding='utf8')
        proc = subprocess.run([sys.executable,'-B',str(ROOT/'worker.py'),'launch',str(path)],cwd=ROOT,
            capture_output=True, timeout=180, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        assert proc.returncode == 0, proc.stderr.decode('utf8','replace')[-2400:]
        data = json.loads((folder/'status.json').read_bytes())
        if expect_rejection:
            assert data['state']=='FAILED' and '边界' in data['error'], data
            report['results'][label] = dict(state='FAILED',expected=True,reason='partition boundary')
            print('PASS out-of-partition command rejected',flush=True)
            return data
        assert data['state'] in ('TIME_LIMIT','COMPLETED'), (data, proc.stderr.decode('utf8','replace')[-2400:])
        comm = data['communication']
        observed = data['observation_map']
        assert sum(comm['local_samples']) == observed['seen'] == observed['accepted'] == data['samples'] > 0
        record = report['results'][label] = dict(backend=d['backend'],state=data['state'],
            step=data['step'],time_s=data['time_s'],all_observations=observed['accepted'],
            uav1_start=data['trajectory'][0],uav1_end=data['position'],communication=comm)
        if comm['enabled']:
            assert comm['attempted'] == data['samples']*(d['aircraft_count']-1)
            assert comm['attempted'] == sum(comm[k] for k in ('lost','out_of_range','delivered','pending'))
            leader = data['leader_observation_map']
            assert leader['accepted'] == comm['local_samples'][0]+comm['leader_received']
            assert sum(comm['received_by_uav']) == comm['delivered']
            with (folder/'communication.csv').open(encoding='utf8') as f:
                rows = list(csv.DictReader(f))
            record.update(leader_observations=leader['accepted'], first_packet=rows[0],
                log_sha256=hashlib.sha256((folder/'communication.csv').read_bytes()).hexdigest())
            assert len(rows) == data['samples']
            assert len({(r['source_uav'],r['local_index_1based']) for r in rows}) == len(rows)
            for name in ('lost','out_of_range','delivered','pending'):
                assert sum(int(r[name+'_mask']).bit_count() for r in rows) == comm[name]
            for r in rows:
                if r['delivered_s']:
                    assert float(r['delivered_s'])+1e-10 >= float(r['due_s'])
        else:
            assert not (folder/'communication.csv').exists()
            assert 'leader_observation_map' not in data and comm['attempted']==0
        print(label, data['state'], data['step'], json.dumps(comm), flush=True)
        return data

    zero = dict(enabled=True, loss_pct=0, delay_ms=0, range_m=500)
    if '--webots' in sys.argv:
        pair = run('webots_pair',dict(zero,delay_ms=100),backend='webots')
        assert pair['flight']['shared_world'] and pair['communication']['delivered'] > 0
    base = run('off', {})
    full = run('full',zero)
    delayed = run('delayed',dict(zero,delay_ms=100))
    remote = run('remote',dict(zero,range_m=1))
    blocked = run('blocked',dict(zero,loss_pct=100))
    samples = full['samples']
    assert full['communication']['delivered'] == samples
    assert delayed['communication']['pending'] > 0
    assert remote['communication']['out_of_range'] == blocked['communication']['lost'] == samples
    for case in (full, delayed, remote, blocked):
        assert base['observation_map'] == case['observation_map'] and base['trajectory'] == case['trajectory']
        assert [a['trajectory'] for a in base['aircraft']]==[a['trajectory'] for a in case['aircraft']]
    mixed = dict(zero, loss_pct=35, delay_ms=110, seed=301)
    a = run('mixed',mixed,aircraft_count=8,survey_lines=8)
    b = run('repeat',mixed,aircraft_count=8,survey_lines=8)
    assert a['communication']==b['communication'] and a['communication']['lost']>0
    assert (root/'runs/mixed/communication.csv').read_bytes()==(root/'runs/repeat/communication.csv').read_bytes()
    example = ROOT/'docs/多机观测共享示例.py'
    result = workbench_library.source(server,dict(name=example.name,data=base64.b64encode(example.read_bytes())))
    plugin = workbench_library.register(server,dict(code=result['code'],entry='plan',mode='online'))
    linked = run('online',dict(zero,delay_ms=100),planner=plugin['id'])
    dropped = run('online_blocked',dict(zero,delay_ms=100,loss_pct=100),planner=plugin['id'])
    assert linked['state'] == dropped['state'] == 'COMPLETED'
    assert linked['communication']['passed_to_planner'][0]>0
    assert dropped['communication']['passed_to_planner']==[0,0]
    north = linked['trajectory'][0][1]
    assert linked['position'][1] > north > dropped['position'][1]
    print('PASS causal online branch, UAV1 north positions (m)', north, linked['position'][1], dropped['position'][1])
    large = run('online_8',mixed,aircraft_count=8,planner=plugin['id'])
    assert large['state']=='COMPLETED' and all(large['communication']['passed_to_planner'])
    assert all(a['collision']['nearest_aircraft']['clearance_m']>0 for a in large['aircraft'])
    src = b'def plan(bounds_m):\n    return [[bounds_m[0],bounds_m[3]+1]]'
    result = workbench_library.source(server,dict(name='outside.py',data=base64.b64encode(src)))
    outside = workbench_library.register(server,dict(code=result['code'],entry='plan',mode='route'))
    run('outside',zero,planner=outside['id'],expect_rejection=True)
    if '--report' in sys.argv:
        output = ROOT/'output/r21/fleet_link.json'
        output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(json.dumps(report,indent=2,allow_nan=False),encoding='utf8')


if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='r21_fleet_') as folder:
        os.environ['AEROMAG_WORKSPACE'] = folder
        unit_checks(Path(folder))
        verify_worker(Path(folder))
