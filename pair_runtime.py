"""Flight runtime for two synchronized Webots robots, owned by controller 1."""
from dataclasses import replace
import json
from types import SimpleNamespace
import time

import numpy as np
from scipy.spatial.transform import Rotation
import yaml

from guide_map.models import DroneState, TrajectoryCommand
from guide_map.sensor import VirtualMagnetometerArray
from collision_webots import verify_loaded
from fleet_run import recorder, save_fleet
from fleet_link import ObservationChannel
from worker import publish
from world_collision import Guard, check_initial_fleet, check_fleet


def state_at(node,timestamp):
    # A Supervisor may read peer rigid-body pose, never its private sensors.
    # Convert the actual world pose to the same ENU/xyzw contract as a single
    # flight before applying each instrument's lever arm and error model.
    velocity=np.asarray(node.getVelocity(),float)
    orientation=Rotation.from_matrix(np.asarray(node.getOrientation()).reshape(3,3)).as_quat()
    return DroneState(timestamp_s=timestamp,position_world_m=np.asarray(node.getPosition(),float),
                      orientation_world_xyzw=orientation,velocity_world_mps=velocity[:3],
                      angular_velocity_world_rps=velocity[3:])


def rendezvous(folder,number,drone,cfg,peer):
    robot=drone.robot
    cfg['_hover_check']=True
    state=drone.reset()
    robot.setCustomData('ready')
    other=peer.getField('customData')
    launch=None
    while True:
        now=robot.getTime()
        if now>2*cfg['drone']['takeoff_timeout_s']:
            raise RuntimeError('等待两架无人机同时到达测量高度超时')
        if launch is None:
            signal=other.getSFString()
            if number==1 and signal=='ready':
                launch=now+10*drone.control_timestep_s
                robot.setCustomData('begin '+str(launch))
            elif number==2 and signal.startswith('begin '):
                launch=float(signal.split()[1])
        if launch is not None and now>=launch-1.e-6:
            if abs(now-launch)>1.e-6:raise RuntimeError('Webots 双机测量起始时钟不同步')
            break
        state=drone.step()
        if drone.flight_failed:raise RuntimeError(drone.failure_reason)
    cfg['_hover_check']=False
    drone.time_origin_s=robot.getTime()
    drone.last_state_time_s=0.
    drone._last_state=replace(state,timestamp_s=0.)
    drone.set_trajectory(TrajectoryCommand(np.array(cfg['_waypoints']),speed_mps=cfg['drone']['tracking_speed_mps']))


def follow(drone):
    announced=False
    while True:
        drone.step()
        if drone.flight_failed:
            drone.robot.setCustomData('failed '+drone.failure_reason)
            while drone.robot.step(drone.control_step_ms)!=-1:pass
            return
        if not announced and drone.is_complete():
            drone.robot.setCustomData('done')
            announced=True


def create_planes(folder,drone,peer,volume):
    records=[]
    for i,node in enumerate([drone.self_node,peer],1):
        spec=yaml.safe_load((folder/f'uav{i}/scenario.yaml').read_bytes())
        guard=Guard(spec)
        probe=VirtualMagnetometerArray(volume,spec)
        probe.reset()
        aircraft=SimpleNamespace(self_node=node,control_timestep_s=drone.control_timestep_s,failure_reason='')
        records.append(SimpleNamespace(drone=aircraft,drone_state=state_at(node,0.),collision=guard.report,guard=guard,
            config=spec,sensor=probe,terrain=drone.terrain,trajectory_history=[],samples=[],state='RUNNING',
            step_count=0,simulation_time_s=0.))
    check_initial_fleet(records)
    meta=json.loads((folder/'webots_collision.json').read_bytes())
    for e in records:e.collision['native_triangles']=meta['object_triangles']
    return records


def update(planes,step,timestamp):
    previous=[(e.drone_state.position_world_m.copy(),len(e.samples)) for e in planes]
    for e in planes:
        e.step_count=step
        e.simulation_time_s=timestamp
        state=e.drone_state=state_at(e.drone.self_node,timestamp)
        e.trajectory_history.append(state.position_world_m.copy())
        event=e.guard.test(state,e.drone)
        if event:
            kind,index,reason=event
            e.state='FAILED'
            e.drone.failure_reason=reason
            e.collision['event']=dict(kind=kind,object_id=index,time_s=timestamp,message=reason,
                                      position=state.position_world_m.tolist())
    check_fleet(planes,previous)
    if any(e.state=='FAILED' for e in planes):return False
    for e in planes:
        if e.state=='RUNNING' and e.sensor.due(timestamp):
            e.samples.extend(e.sensor.sample_due(e.drone_state))
    return True


def command(folder):
    try:return json.loads((folder/'command.json').read_bytes())
    except (FileNotFoundError,PermissionError,json.JSONDecodeError):return {}


def lead(folder,drone,cfg,peer,volume):
    with ObservationChannel(folder,cfg,2) as channel:
        run_pair(folder,drone,cfg,peer,volume,channel)
    drone.robot.simulationQuit(0)


def run_pair(folder,drone,cfg,peer,volume,channel):
    planes=create_planes(folder,drone,peer,volume)
    actual=json.loads((folder/'uav1/physics_manifest.json').read_bytes())['loaded']
    effective=dict(cfg,_web_run_dir=str(folder),_fleet_count=2,aircraft=[
        dict(start=e.config['drone']['initial_position_enu_m'],planner=e.config['planner'],
             sensors=e.config['magnetometers']) for e in planes],field_volume=cfg['_forward']['grid'],
        _flight_model_scope=dict(model=cfg['_quad']['model'],vehicle_specific_calibration=False,
            assembly_drives_dynamics=True,loaded=actual,physics_digest=cfg['_quad']['digest'],
            shared_world=True,measurement_origin_s=drone.time_origin_s))
    (folder/'effective_config.json').write_text(json.dumps(effective,ensure_ascii=False),encoding='utf8')
    def publish_pair(path,data):
        data['flight'].update(control_version='velocity_v2',shared_world=True,
            level_m=cfg['_webots_pair']['level_m'],mass_kg=drone.loaded['mass_kg'])
        publish(path,data)
    snapshot,capture=recorder(folder,publish_pair,planes,'partition_webots',channel)
    signal=peer.getField('customData')
    last=0.
    step=0
    terminal='FAILED'
    while True:
        now=drone.robot.getTime()-drone.time_origin_s
        if not update(planes,step,now):break
        channel.advance(planes)
        capture()
        other=signal.getSFString()
        if drone.flight_failed or other.startswith('failed'):
            failed=planes[0] if drone.flight_failed else planes[1]
            failed.state='FAILED'
            failed.drone.failure_reason=drone.failure_reason or other.removeprefix('failed ')
            break
        # An aircraft with fewer strips still has to hold its position while
        # its peer flies. Do not overweight that endpoint in the measured map.
        if drone.is_complete():planes[0].state='HOLDING'
        if other=='done':planes[1].state='HOLDING'
        if all(e.state=='HOLDING' for e in planes):
            terminal='COMPLETED'
            break
        if step>=cfg['drone']['max_steps']:
            terminal='TIME_LIMIT'
            break
        if step%8==0:
            cmd=command(folder)
            if cmd.get('command')=='pause':
                # A transient sharing violation must never unfreeze the world.
                # Acknowledge even a new pause that overtook an unread resume.
                sequence=object()
                while cmd.get('command') not in ('resume','stop'):
                    if cmd.get('command')=='pause' and sequence!=cmd.get('sequence'):
                        sequence=cmd.get('sequence')
                        snapshot('PAUSED','双机 Webots 已暂停',pause_sequence=sequence)
                    time.sleep(.075)
                    cmd=command(folder)
                last=0.
            if cmd.get('command')=='stop':
                terminal='STOPPED'
                break
            if time.monotonic()-last>.45:
                snapshot('RUNNING','两架拼装机 · 共享 Webots 物理世界')
                last=time.monotonic()
        drone.step()
        step+=1
    for e in planes:
        if e.state!='FAILED':e.state='STOPPED' if terminal=='FAILED' else terminal
    channel.finish()
    save_fleet(folder,planes)
    snapshot(terminal,'双机 Webots · 已保存航迹与磁测记录')


def operate(folder,number,drone,cfg,volume):
    peer=drone.robot.getFromDef(f'PAIR_{3-number}')
    if peer is None:raise RuntimeError('未加载第二个 Webots 刚体')
    verify_loaded(SimpleNamespace(collision={},drone=drone),folder)
    if number==1:publish(folder,dict(state='PREPARING',message='双机 Webots · 两机独立起飞并等待共同测量时刻'))
    rendezvous(folder,number,drone,cfg,peer)
    if number==1:lead(folder,drone,cfg,peer,volume)
    else:follow(drone)
