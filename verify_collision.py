"""R19 acceptance checks. Optional --flight uses the isolated R18 Zurich terrain."""
import json
from pathlib import Path
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace
import tempfile

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
os.environ.update(OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='2',MKL_NUM_THREADS='2',NUMBA_NUM_THREADS='2')
import numpy as np
import world_collision as wc


def terrain_contacts(s):
    """Exercise the actual world writer without launching Webots."""
    from collision_webots import attach
    template=('DEF GUIDE_DEM ElevationGrid { height [ ] }\n'
              'DEF GUIDE_COLLISION_DEM ElevationGrid { height [ ] }')
    axis=[-10.,10.]
    # Old bare/surface rasters and new high-resolution guard overlays.
    (s.DATA/'relief').mkdir()
    for index,h in enumerate(([[10,0],[0,10]],[[0,10],[10,0]],[[10,0],[0,10]])):
        site=dict(preview=dict(x=axis,y=axis,z=np.zeros((2,2))))
        world={}
        if index==0:site['preview']['z']=h
        elif index==1:site['preview']['surface']=h
        else:
            key='a'*64
            np.asarray(h,dtype='<f4').tofile(s.DATA/'relief'/(key+'.bin'))
            world.update(terrainGuardKey=key,terrainGuardShape=[2,2])
        cfg=dict(_collision=wc._files(s,site,world),drone=dict(initial_position_enu_m=[0,0,8]))
        output=attach(template,cfg,s.DATA)
        native=np.fromstring(output.split('GUIDE_COLLISION_DEM')[1].split('[')[1].split(']')[0],sep=' ')
        assert np.allclose(native.reshape(2,2),np.asarray(h)+wc.NATIVE_OFFSET_M,rtol=0,atol=1.e-9)
        guard=wc.Guard(cfg)
        # Clipped diagonal endpoints lie inside rectangle edges, not corners.
        box=(-3.,3.,-1.,1.)
        assert guard.terrain.max_box(*box)<6.
        assert 10.05<=guard.terrain.contact_max_box(*box)<10.050001
        assert guard.segment([-3.,0.,8.],[3.,0.,8.])[0]=='terrain'
        assert guard.segment([-3.,0.,11.],[3.,0.,11.]) is None
        try:wc.check_start(cfg)
        except ValueError as e:assert '净空不足' in str(e)
        else:raise AssertionError('Unsafe start on a diagonal ridge accepted')
        cfg['drone']['initial_position_enu_m'][2]=11.
        wc.check_start(cfg)


def controls():
    from collision_webots import _object_mesh, _slabs
    sys.path.insert(0,str(ROOT.parent/'SECON_GGIPP_20261029/simulation-platform/platform/engine/src'))
    from flight_execution import survey_altitudes, measured_velocity
    assert measured_velocity(SimpleNamespace(velocity_world_mps=[3.,-4.,-2.]))==dict(
        horizontal_speed_mps=5.,vertical_speed_mps=-2.)
    invalid=measured_velocity(SimpleNamespace(velocity_world_mps=[float('nan'),0.,float('inf')]))
    assert invalid==dict(horizontal_speed_mps=None,vertical_speed_mps=None)
    with tempfile.TemporaryDirectory(prefix='collision-',dir=ROOT/'output') as tmp:
        s=SimpleNamespace(DATA=Path(tmp))
        terrain_contacts(s)
        axis=np.arange(-15,16).astype(float)
        site=dict(preview=dict(x=axis,y=axis,z=np.zeros((31,31))))
        outer=[[-1,-1],[1,-1],[1,0],[0,0],[0,1],[-1,1]]
        world=dict(trees=[[4,4,0,12,1.5]],buildings=[[outer,0.,8.,'survey']],
                   bridgeDecks=[[[[-3,-6],[3,-6],[3,-5],[-3,-5]],6.,7.,'bridge']])
        area=sum(.5*wc._side(a,b,c) for a,b,c in _slabs(outer))
        assert abs(area-3)<1e-8
        mesh,n=_object_mesh(world)
        assert n and 'IndexedFaceSet' in mesh
        meta=wc._files(s,site,world)
        with np.load(meta['path'],allow_pickle=False) as data:
            terrain=SimpleNamespace(x_m=axis,y_m=axis,elevation_m=data['elevation_m'])
            distances,altitudes,ends=survey_altitudes(terrain,np.array([-12.,0.,10.]),
                np.array([[12.,0.,10.]]),10.,.5,.5)
            assert altitudes[ends[0]]>10 and max(altitudes)>=18
            assert np.all(np.abs(np.diff(altitudes))<=.5*np.diff(distances)+1.e-8)
        # Raw mesh quantisation must never change the geological bed.
        site2=dict(site,manifest=dict(resolution_m=.25),preview=dict(site['preview'],surface=np.ones((31,31))))
        x,y,z=wc._shape(s,site2,world)[:3]
        assert np.allclose(z,1.02) and not np.any(site['preview']['z'])
        guard=wc.Guard(dict(_collision=dict(meta,body_radius_m=.2)))
        assert guard.segment([-6,-.5,4],[6,-.5,4])[0]=='building'
        assert guard.segment([.7,.7,3],[.7,.8,3]) is None
        assert guard.segment([-10,4,8],[12,4,8])[0]=='tree'
        assert guard.segment([-10,4,13],[12,4,13]) is None
        assert guard.segment([0,-9,2],[0,-4,2]) is None
        assert guard.segment([0,-9,6.9],[0,-4,6.9])[0]=='bridge'
        assert guard.segment([8,10,3],[8,10,.1])[0]=='terrain'
        assert guard.segment([8,10,3],[8,10,.24])[0]=='terrain'
        assert guard.segment([8,10,3],[8,10,.26]) is None
        assert guard.segment([8,10,3],[14.95,10,2])[0]=='boundary'
        for launch in ([0,0,5],[14.95,10,2]):
            try:wc.check_start(dict(_collision=dict(meta),drone=dict(initial_position_enu_m=launch)))
            except ValueError:pass
            else:raise AssertionError('Unsafe launch accepted')
        valid=dict(_collision=dict(meta),drone=dict(initial_position_enu_m=[0,0,10]))
        wc.check_start(valid)
        assert valid['_collision']['body_radius_m']>0
        valid.update(_fleet_count=2,_web_survey_lines=3)
        valid['drone']['terrain_tracking_clearance_m']=10.
        wc.check_start(valid)
        valid['_web_survey_lines']=60
        try:wc.check_start(valid)
        except ValueError as e:assert '间距' in str(e)
        else:raise AssertionError('Overlapping fleet accepted')
        def aircraft(x):
            return SimpleNamespace(collision=dict(event=None,body_radius_m=.4),state='RUNNING',samples=[1,2],
                drone_state=SimpleNamespace(position_world_m=np.array([x,0.,3.])),simulation_time_s=.1,
                drone=SimpleNamespace(control_timestep_s=.1))
        try:wc.check_initial_fleet([aircraft(.2),aircraft(.8)])
        except ValueError as e:assert '重叠' in str(e)
        else:raise AssertionError('Overlapping starts accepted')
        planes=[aircraft(1),aircraft(-1)]
        wc.check_initial_fleet(planes)
        wc.check_fleet(planes,[(np.array([-1.,0.,3.]),1),(np.array([1.,0.,3.]),1)])
        assert all(e.state=='FAILED' and e.samples==[1] and e.collision['event']['kind']=='aircraft' for e in planes)
        assert planes[0].collision['nearest_aircraft']==dict(id=2,time_s=.05,center_distance_m=0.,clearance_m=-.8)
        samples=[]
        drone=SimpleNamespace()
        engine=SimpleNamespace(config=dict(_collision=dict(meta,body_radius_m=.2)),drone=drone,step_count=0,
                              _sample_if_due=lambda:samples.append(1))
        wc.install(engine)
        for i,x in enumerate((-5.,5.)):
            engine.step_count=i
            engine.drone_state=SimpleNamespace(position_world_m=np.array([x,-.5,3]),timestamp_s=float(i))
            engine._sample_if_due()
        assert len(samples)==1 and drone.flight_failed
        from worker import FlightPathError, hover_probe, verify_backend
        frozen=dict(_web_backend='webots',drone=dict(backend='webots'),
                    terrain=dict(path=meta['path']),_collision=meta,_fleet_count=2)
        verify_backend(frozen)
        for bad,controller in ((frozen,True),(dict(frozen,_hover_check=True),False),
                                (dict(frozen,_collision=None),False),
                                (dict(frozen,_web_backend='kinematic'),False),
                                (dict(frozen,terrain=dict(path='different.npz')),False)):
            try:verify_backend(bad,controller=controller)
            except ValueError:pass
            else:raise AssertionError('Unsafe worker entry accepted')
        def hover_state(t,x):
            return SimpleNamespace(timestamp_s=t,position_world_m=np.array([x,-.5,3.]),velocity_world_mps=np.zeros(3))
        hover=SimpleNamespace(control_timestep_s=.25,initial_position=np.array([-5.,-.5,3.]),
            reset=lambda:hover_state(0.,-5.),flight_failed=False,execution_status=lambda:{})
        ok=[hover_state(k*.25,-5.) for k in range(1,21)]
        hover.step=lambda:ok.pop(0)
        check_config=dict(_collision=dict(meta,body_radius_m=.2))
        good=hover_probe(hover,wc.Guard(check_config))
        assert good['state']=='COMPLETED' and good['step']==20 and good['time_s']==5.
        for t in [0.,.25]:
            hover.reset=lambda:hover_state(0.,0. if t==0 else -5.)
            hover.step=lambda:hover_state(.25,5.)
            guard=wc.Guard(check_config)
            try:hover_probe(hover,guard)
            except FlightPathError:pass
            else:raise AssertionError('Colliding hover accepted')
            assert guard.report['event']['kind']=='building' and guard.report['event']['time_s']==t
        def crossing_takeoff():
            hover.takeoff_guard(hover_state(0.,-5.),takeoff=True)
            hover.takeoff_guard(hover_state(.25,5.),takeoff=True)
        hover.reset=crossing_takeoff
        guard=wc.Guard(check_config)
        try:hover_probe(hover,guard)
        except FlightPathError:pass
        else:raise AssertionError('Colliding take-off accepted')
        assert guard.report['event']['phase']=='takeoff'
        print('controls OK',engine.collision,flush=True)


def flight(folder,backend,quad=False,steps=100,fleet=1):
    os.environ['AEROMAG_WORKSPACE']=str(folder)
    import server,world_builder,forward_scene,yaml
    server.seed_resources()
    source=ROOT/'output'/'qa_r18'
    siteid='asset_3df9f4a3164c'
    f=source/'assets'/(siteid+'.json')
    if not f.exists():raise FileNotFoundError('Missing isolated Zurich fixture: '+str(f))
    site=json.loads(f.read_bytes())
    for sub,pattern in [('world_cache','*.osm.json'),('relief',site['manifest']['relief']+'.bin')]:
        target=folder/sub
        target.mkdir(exist_ok=True)
        for path in (source/sub).glob(pattern):
            if not (target/path.name).exists():shutil.copyfile(path,target/path.name)
    server.write_json(folder/'assets'/f.name,site)
    d=json.loads((source/'runs'/'run_dae6c14f101f'/'draft.json').read_bytes())
    d['backend']=backend
    d['aircraft_count']=fleet
    if quad:
        info=json.loads((ROOT/'docs'/'机型预设'/'四旋翼物理试飞示例.json').read_bytes())
        d['vehicle_asset']='asset_000000000003'
        server.write_json(folder/'assets'/(d['vehicle_asset']+'.json'),
                          dict(id=d['vehicle_asset'],kind='vehicle',info=info,sha256='test',name='Test quad'))
    world=world_builder.build(server,site,False)
    preview=wc.preview(server,site,world)
    assert preview['counts']['buildings']>0
    p=site['preview']
    launch=[0.,0.,preview['surface'][len(p['y'])//2][len(p['x'])//2]+20]
    d['drone']['initial_position_enu_m']=launch
    d['world_revision']=preview['revision']
    cfg,geo,terrain=server.validate(d)
    assert cfg['_collision']['revision']==preview['revision']
    assert np.allclose(terrain.elevation_m,preview['surface'])
    print('generating field',preview['counts'],flush=True)
    field=forward_scene.prepare(folder,cfg,geo,terrain)
    src=forward_scene.check(folder,cfg,geo,terrain,field['key'])
    print('SimPEG ready',field['key'],flush=True)
    run=folder/('quad' if quad else 'fleet' if fleet>1 else backend)
    run.mkdir(exist_ok=True)
    wc.freeze(cfg,run)
    cfg.update(_web_backend=backend,_web_run_dir=str(run))
    cfg['drone'].update(backend=backend,max_steps=steps)
    cfg['geology']['source']=str(run/'geology.yaml')
    (run/'geology.yaml').write_text(yaml.safe_dump(geo,allow_unicode=True),encoding='utf8')
    shutil.copyfile(src,run/'field.npz')
    scenario=run/'scenario.yaml'
    scenario.write_text(yaml.safe_dump(cfg,allow_unicode=True,sort_keys=False),encoding='utf8')
    for name in ['status.json','command.json','webots_collision.json','flight_commands.jsonl']:
        (run/name).unlink(missing_ok=True)
    with (run/'worker.log').open('w',encoding='utf8') as out:
        p=subprocess.run([sys.executable,'-B',str(ROOT/'worker.py'),'launch',str(scenario)],cwd=ROOT,
                         stdout=out,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    status=json.loads((run/'status.json').read_bytes())
    print(backend,quad,{k:status.get(k) for k in ('state','samples','step','message','error','flight')},flush=True)
    assert p.returncode==0
    assert status['state']=='TIME_LIMIT' and status['step']==steps
    assert status['flight']['valid_samples']==status['samples']>0
    speed=status['flight']
    assert speed['horizontal_speed_mps']>=0 and np.isfinite(speed['vertical_speed_mps'])
    if backend=='kinematic':
        assert np.isclose(cfg['drone']['tracking_speed_mps'],speed['horizontal_speed_mps'])
        assert abs(speed['vertical_speed_mps'])<1.e-6
    assert status['flight']['collision']['event'] is None
    if fleet>1:
        assert len(status['aircraft'])==fleet
        assert all(a['collision']['nearest_aircraft']['clearance_m']>0 for a in status['aircraft'])
        assert all(np.isclose(a['horizontal_speed_mps'],speed['horizontal_speed_mps'])
                   and abs(a['vertical_speed_mps'])<1.e-6 for a in status['aircraft'])
        assert all(p['collision']['event'] is None and p['collision']['segments']==steps for p in status['aircraft'])
    if backend=='webots':
        report=json.loads((run/'webots_collision.json').read_bytes())
        assert report['object_triangles']>0 and report['revision']==preview['revision']
        assert status['flight']['collision']['native_triangles']==report['object_triangles']
        print('native collider',report,flush=True)


if __name__=='__main__':
    (ROOT/'output').mkdir(exist_ok=True)
    controls()
    with tempfile.TemporaryDirectory(prefix='qa_flight_',dir=ROOT/'output') as tmp:
        folder=Path(tmp)
        steps=2000 if '--long' in sys.argv else 100
        if '--flight' in sys.argv:
            flight(folder,'kinematic')
            flight(folder,'webots',steps=steps)
        if '--quad' in sys.argv:flight(folder,'webots',True,steps=steps)
        if '--fleet' in sys.argv:flight(folder,'kinematic',fleet=3)
