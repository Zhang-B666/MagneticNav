"""Integrated worker regression for the shared two-quad Webots runtime."""
import hashlib
from dataclasses import replace
from types import SimpleNamespace
import numpy as np
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import yaml

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
import verify_control
import webots_pair


def prepare(folder,crossing):
    import verify_control
    scenario=SimpleNamespace(control='velocity_v2',quad=True,hover=False,crosswind=0.,
                             half_width=40.,speed=4.,steps=4500)
    shared=verify_control.prepare_fixture(folder,scenario,verify_control.load_archive())
    shared['_webots_pair']=dict(tasks=[dict(start=[0.,north,44.],pad=shared['drone']['launch_pad_height_m'],
        lines=[north],points=[[0.,-north,44.]] if crossing else [[-40.,north,44.],[40.,north,44.]]) for north in (-15.,15.)])
    return webots_pair.build_project(folder,shared,probe_only=True)


def execute(folder,crossing):
    world=prepare(folder,crossing)
    WEBOTS=webots_pair.WEBOTS
    exe=WEBOTS/'msys64/mingw64/bin/webots.exe'
    result=subprocess.run([str(exe),'--batch','--mode=fast','--minimize','--no-rendering',
        '--stdout','--stderr',f'--port={23000+os.getpid()%12000}',str(world)],cwd=folder,
        env=dict(os.environ,WEBOTS_HOME=str(WEBOTS)),capture_output=True,timeout=300)
    if result.returncode or not all((folder/f'uav{i}'/'report.json').exists() for i in (1,2)):
        print(result.stdout.decode('utf8','replace')[-1800:],result.stderr.decode('utf8','replace')[-1800:])
        raise RuntimeError('Webots two-aircraft controller failed')
    reports=[json.loads((folder/f'uav{i}'/'report.json').read_bytes()) for i in (1,2)]
    print(json.dumps(reports,allow_nan=False,ensure_ascii=False))
    a,b=reports
    assert a['origin_s']==b['origin_s'] and a['step']==b['step']
    assert all(p['valid']==p['samples']>0 and p['measured_cells']>0 for p in reports)
    assert a['samples']==b['samples'] and a['time_digest']==b['time_digest']
    if crossing:
        assert all(p['native_contact'] and p['last_sample_s']<p['time_s']<p['native_contact']['time_s']
                   for p in reports)
    assert a['state']==b['state']==('aircraft' if crossing else 'completed')
    assert abs(a['min_clearance_m']-b['min_clearance_m'])<1.e-5
    assert min(p['max_tilt_deg'] for p in reports)>0.
    return reports


def mission(folder,number,drone,cfg,volume):
    from guide_map.models import TrajectoryCommand
    from guide_map.sensor import VirtualMagnetometer
    from collision_webots import verify_loaded
    from observation_map import ObservedGrid
    from world_collision import Guard
    run=folder/f'uav{number}'
    supervisor=drone.robot
    peer=supervisor.getFromDef(f'PAIR_{3-number}')
    if peer is None:raise RuntimeError('Second aircraft missing')
    guard=Guard(cfg)
    verify_loaded(SimpleNamespace(collision=guard.report,drone=drone),folder)
    probe=VirtualMagnetometer(volume,cfg)
    cells=ObservedGrid(volume.x_m,volume.y_m)
    cfg['_hover_check']=True
    state=drone.reset()
    # Both robots are controlled by the same WorldInfo clock. Hold until
    # the scheduled take-off allowance has elapsed for both controllers.
    while supervisor.getTime()<30.-1.e-6:
        state=drone.step()
        if drone.flight_failed:raise RuntimeError(drone.failure_reason)
    if abs(supervisor.getTime()-30.)>1.e-6:raise RuntimeError('Take-off missed the flight window')
    cfg['_hover_check']=False
    drone.time_origin_s=supervisor.getTime()
    drone.last_state_time_s=0.
    drone._last_state=state=replace(state,timestamp_s=0.)
    drone.set_trajectory(TrajectoryCommand(np.array(cfg['_waypoints']),speed_mps=cfg['drone']['tracking_speed_mps']))
    last=None
    closest=float('inf')
    first_arrival=None
    observations=[]
    peak_speed=0.
    reason='timeout'
    for step in range(cfg['drone']['max_steps']):
        now=state.timestamp_s
        own=np.asarray(drone.self_node.getPosition(),float)
        other=np.asarray(peer.getPosition(),float)
        relative=own-other
        if last is None:last=relative
        change=relative-last
        f=np.clip(-float(last@change)/max(float(change@change),1.e-20),0.,1.)
        gap=float(np.linalg.norm(last+f*change))-2*guard.radius
        closest=min(closest,gap)
        last=relative
        if gap<=0:
            reason='aircraft'
            break
        hit=guard.test(state,drone)
        if hit or drone.flight_failed:
            reason=hit[0] if hit else str(drone.failure_reason)
            break
        peak_speed=max(peak_speed,float(np.linalg.norm(state.velocity_world_mps[:2])))
        if probe.due(now):
            sample=probe.sample(state)
            observations.append(sample)
            cells.append([sample],number)
        if first_arrival is None and drone.is_complete():
            first_arrival=step
            supervisor.setCustomData(str(step))
        other_arrival=peer.getField('customData').getSFString()
        if first_arrival is not None and other_arrival and step>=max(first_arrival,int(other_arrival))+4:
            reason='completed'
            break
        state=drone.step()
    values=np.array([s.tmi_total_nt for s in observations if s.valid])
    timing=np.asarray([round(s.timestamp_s*1000) for s in observations],dtype='<i8')
    native=None
    if reason=='aircraft':
        # Test-only contact witness: data acquisition has already stopped.
        # Continue the same physical state at native solver timesteps for
        # at most 0.2 s, with the last motor commands and no more sampling.
        for _ in range(25):
            if supervisor.step(drone.basic_timestep_ms)==-1:break
            contacts=drone.self_node.getContactPoints(True)
            if contacts:
                native=dict(time_s=supervisor.getTime()-drone.time_origin_s,points=len(contacts),
                    center_distance_m=float(np.linalg.norm(np.subtract(drone.self_node.getPosition(),peer.getPosition()))))
                break
    output=dict(number=number,state=reason,origin_s=drone.time_origin_s,step=step,time_s=now,
        time_digest=hashlib.sha256(timing.tobytes()).hexdigest(),native_contact=native,
        position=own.tolist(),min_clearance_m=closest,peak_speed_mps=peak_speed,
        terrain_clearance_m=guard.report['minimum_clearance_m'],body_radius_m=guard.radius,
        native_triangles=guard.report['native_triangles'],max_tilt_deg=drone.execution_status()['max_tilt_deg'],
        measured_cells=len(cells.accumulators),samples=len(observations),valid=len(values),
        last_sample_s=observations[-1].timestamp_s if observations else None,
        field_range_nt=[float(values.min()),float(values.max())] if len(values) else None)
    report=run/'report.json'
    tmp=report.with_suffix('.tmp')
    tmp.write_text(json.dumps(output,allow_nan=False),encoding='utf8')
    tmp.replace(report)
    # One controller owns shutdown, after both report files are committed.
    for _ in range(100):
        if number==1 and (folder/'uav2/report.json').exists():
            supervisor.simulationQuit(0)
            return
        if supervisor.step(drone.control_step_ms)==-1:return
    raise RuntimeError('Pair failed to synchronize shutdown')


def verify(folder,mode):
    args=SimpleNamespace(control='velocity_v2',quad=True,hover=False,crosswind=0.,
                            half_width=194.75,speed=5.,steps=100 if mode=='short' else 50000)
    cfg=verify_control.prepare_fixture(folder,args,verify_control.load_archive())
    from guide_map.terrain import load_terrain
    terrain=load_terrain(cfg)
    cfg['_fleet_count']=2
    for override in ({'_fleet_count':3},{'_web_control':'stock_v1'},{'_quad':None},{'_web_survey_lines':200}):
        try:webots_pair.validate(dict(cfg,**override),terrain)
        except ValueError:pass
        else:raise AssertionError('Rejected pair configuration accepted')
    if mode=='kinematic':
        cfg.update(_fleet_count=3,_web_survey_lines=6,_web_backend='kinematic',_fit_domain_to_loaded_terrain=True)
        cfg['drone'].update(backend='kinematic',max_steps=100)
        cfg.pop('_quad')
    else:
        if mode=='mixed':cfg['_web_survey_lines']=3
        print(webots_pair.validate(cfg,terrain),flush=True)
    path=folder/'scenario.yaml'
    path.write_text(yaml.safe_dump(cfg,allow_unicode=True),encoding='utf8')
    def issue(name):
        tmp=folder/'writing-command.tmp'
        tmp.write_text(json.dumps(dict(command=name,sequence=time.time_ns())),encoding='utf8')
        tmp.replace(folder/'command.json')
    with (folder/'worker.log').open('w',encoding='utf8') as log:
        proc=subprocess.Popen([sys.executable,'-B',str(ROOT/'worker.py'),'launch',str(path)],cwd=ROOT,
            stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        deadline=time.monotonic()+300
        last=''
        pause=None
        resumed=False
        while proc.poll() is None:
            if time.monotonic()>deadline:
                issue('stop')
                raise TimeoutError('pair worker timed out')
            time.sleep(.08)
            try:s=json.loads((folder/'status.json').read_bytes())
            except (FileNotFoundError,PermissionError,json.JSONDecodeError):continue
            if s['state']!=last:
                print('state',s['state'],s.get('step'),s.get('message'),flush=True)
                last=s['state']
            if mode=='controls' and s['state']=='RUNNING' and s['step']>20:
                if not resumed:issue('pause')
                elif s['step']>pause+20:issue('stop')
            if mode=='controls' and s['state']=='PAUSED' and not resumed:
                pause=s['step']
                time.sleep(.4)
                assert json.loads((folder/'status.json').read_bytes())['step']==pause
                issue('resume')
                resumed=True
    result=json.loads((folder/'status.json').read_bytes())
    if result['state']=='FAILED':print((folder/'worker.log').read_text(encoding='utf8',errors='replace')[-2300:])
    print(result.get('error',''),result.get('flight'),flush=True)
    assert result['state']==dict(short='TIME_LIMIT',controls='STOPPED',full='COMPLETED',mixed='COMPLETED',kinematic='TIME_LIMIT')[mode]
    assert len(result['aircraft'])==cfg['_fleet_count']
    assert bool(result['flight'].get('shared_world'))==(mode!='kinematic')
    assert result['observation_map']['accepted']==result['samples']==result['flight']['valid_samples']>0
    print('cells',len(result['observation_map']['cells']),'samples',result['samples'],'time',result['time_s'])
    rows=[json.loads(row) for row in (folder/'observations.jsonl').read_bytes().splitlines()]
    times=[[s['timestamp_s'] for s in rows if s['aircraft']==k] for k in range(1,cfg['_fleet_count']+1)]
    n=min(map(len,times))
    assert n and all(t[:n]==times[0][:n] for t in times) and len(rows)==result['samples']
    if mode=='mixed':assert len(times[0])>len(times[1])
    print('samples per flight',[len(t) for t in times])
    for i in range(cfg['_fleet_count']):
        name='trajectory.csv' if i==0 else f'trajectory_{i+1:02d}.csv'
        assert len((folder/name).read_bytes().splitlines())==result['step']+2
        print(result['aircraft'][i]['position'])


if __name__=='__main__':
    mode=sys.argv[1] if len(sys.argv)>1 else 'short'
    with tempfile.TemporaryDirectory(dir=ROOT/'output',prefix='r20-integrated-') as tmp:
        if mode in ('crossing','parallel'):
            execute(Path(tmp),mode=='crossing')
        else:
            verify(Path(tmp),mode)
