"""Fly each partition on its own kinematic engine, sharing the frozen field."""
import copy
import csv
import json
import time
import traceback
from contextlib import ExitStack
from route_domain import SurveyEngine
from flight_execution import measured_velocity
from fleet_link import ObservationChannel, PartitionPlanner, band_size
import world_collision


class PartitionEngine(SurveyEngine):
    """One v2 instance per vehicle. Replan only after the fleet tick commits."""
    def __init__(self, config, channel):
        super().__init__(config, magnetic_backend='simpeg', drone_backend='kinematic')
        self.channel = channel
        self.replan = False

    def _fit_domain_to_terrain(self):
        super()._fit_domain_to_terrain()
        cfg = self.config
        index = cfg['_fleet_index']
        count = cfg['_fleet_count']
        planner = cfg['planner']
        west, east = planner['x_limits_m']
        bottom, top = planner['y_limits_m']
        width, guard = band_size(top-bottom, count, cfg['_collision']['body_radius_m'])
        centre = bottom + (index+.5)*width
        self.bounds = (west, east, centre-width/2+guard, centre+width/2-guard)
        planner.update(y_limits_m=list(self.bounds[2:]), y_lines_m=[])
        cfg['drone']['initial_position_enu_m'][:2] = [west, centre]
        cfg['drone']['initial_altitude_mode'] = 'absolute'
        cfg['_web_external_planner'].setdefault('options', {})['fleet'] = dict(
            id=index+1, count=count, communication=dict(self.channel.spec))

    def reset(self):
        self.planner = PartitionPlanner(self.planner, self.channel, self.config['_fleet_index'],
                                        self.bounds, self.config['_web_external_planner'].get('arguments'))
        super().reset()

    def _request_next_managed_segment(self):
        # Do not dispatch just-sampled readings until inter-aircraft collisions
        # have been checked and the same tick has been committed on every craft.
        self.replan = True

    def plan_after_commit(self):
        if self.replan and self.state == 'RUNNING':
            self.replan = False
            super()._request_next_managed_segment()


def run(cfg, folder, publish):
    with ExitStack() as stack:
        planes=[]
        channel=stack.enter_context(ObservationChannel(folder,cfg,cfg['_fleet_count']))
        custom=cfg.get('_fleet_assignment')=='independent_bands_v1'
        if custom != bool(cfg.get('_web_external_planner')) or (not custom and cfg['planner']['provider']!='fixed_lawnmower'):
            raise ValueError('编队算法与分区设置不一致，请重新配置')
        for i in range(cfg['_fleet_count']):
            config=copy.deepcopy(cfg)
            config['_fleet_index']=i
            for sensor in config['magnetometers']:
                sensor['seed']=sensor.get('seed',31001)+i*1000
                sensor['sensor_id']=f"UAV{i+1:02d}_"+sensor['sensor_id']
            config['magnetometer']=config['magnetometers'][0]
            engine=PartitionEngine(config,channel) if custom else SurveyEngine(config,magnetic_backend='simpeg',drone_backend='kinematic')
            world_collision.install(engine)
            stack.callback(engine.close)
            engine.prepare()
            engine.start()
            if custom and engine.planner.mission_complete:
                engine.state='COMPLETED'
            planes.append(engine)
        world_collision.check_initial_fleet(planes)
        channel.advance(planes)
        effective=dict(cfg,aircraft=[dict(start=e.config['drone']['initial_position_enu_m'],
            planner=e.config['planner'],sensors=e.config['magnetometers']) for e in planes],
            field_volume=cfg['_forward']['grid'])
        if custom:
            effective.pop('_web_survey_lines',None)
        (folder/'effective_config.json').write_text(json.dumps(effective,ensure_ascii=False),encoding='utf-8')

        snapshot,capture=recorder(folder,publish,planes,'partition_kinematic',channel)
        tick=0
        paused=False
        sequence=None
        control=folder/'command.json'
        last=0
        while True:
            if tick%32==0 or paused:
                changed=False
                if control.exists():
                    try:
                        cmd=json.loads(control.read_bytes())
                        action=cmd['command']
                        if action=='stop':
                            terminal='STOPPED'
                            break
                        if action in ('pause','resume'):
                            changed=sequence!=cmd.get('sequence') or paused!=(action=='pause')
                            sequence=cmd.get('sequence')
                            paused=action=='pause'
                    except (FileNotFoundError,PermissionError,json.JSONDecodeError):
                        pass
                if changed or (not paused and time.monotonic()-last>.45):
                    mode='分区自定义规划' if custom else '分区定高测量'
                    if paused:snapshot('PAUSED',f'{len(planes)} 架无人机 · 已暂停',pause_sequence=sequence)
                    else:snapshot('RUNNING',f'{len(planes)} 架无人机 · {mode}')
                    last=time.monotonic()
                if paused:
                    time.sleep(.08)
                    continue
            previous=[(e.drone_state.position_world_m.copy(),len(e.samples)) for e in planes]
            for e in planes:
                if e.state=='RUNNING':e.advance()
            world_collision.check_fleet(planes,previous)
            channel.advance(planes)
            if custom and all(e.state not in ('FAILED','TIME_LIMIT') for e in planes):
                for e in planes:
                    try:
                        e.plan_after_commit()
                    except RuntimeError as error:
                        # A rejected next segment cannot invalidate observations
                        # already committed on the shared clock.
                        traceback.print_exc()
                        e.state='FAILED'
                        e.drone.failure_reason=str(error)
                        break
            capture()
            tick+=1
            states={e.state for e in planes}
            if 'FAILED' in states or 'TIME_LIMIT' in states or 'RUNNING' not in states:
                terminal='FAILED' if 'FAILED' in states else 'TIME_LIMIT' if 'TIME_LIMIT' in states else 'COMPLETED'
                break

        for e in planes:
            if e.state=='RUNNING':
                e.state='STOPPED' if terminal=='FAILED' else terminal
        channel.finish()
        save_fleet(folder,planes)
        snapshot(terminal,f'{len(planes)} 架无人机 · 已按机号保存航迹和磁测数据')


def recorder(folder,publish,planes,profile,channel):
    from observation_map import instrumented
    from motion_stream import MotionStream
    publish=MotionStream(instrumented(publish,planes),planes)
    def snapshot(state,message,*,pause_sequence=None):
        data=[]
        for i,e in enumerate(planes):
            points=e.trajectory_history
            trail=[p.tolist() for p in points[::max(1,len(points)//900)]]
            if trail[-1]!=points[-1].tolist():trail.append(points[-1].tolist())
            data.append(dict(id=i+1,state=e.state,position=points[-1].tolist(),trajectory=trail,
                **measured_velocity(e.drone_state),
                orientation_xyzw=e.drone_state.orientation_world_xyzw.tolist(),samples=len(e.samples),
                collision=getattr(e,'collision',None),lines=len(e.config['planner']['y_lines_m'])))
        failure=next(((i,e) for i,e in enumerate(planes,1) if e.state=='FAILED'),None)
        if failure:
            index,failed=failure
            message=f'无人机 {index} · '+(getattr(failed.drone,'failure_reason',None) or '飞行异常')
        publish(folder,dict(state=state,message=message,aircraft=data,**channel.status(planes),
            **(dict(pause_sequence=pause_sequence) if state=='PAUSED' else {}),
            samples=sum(a['samples'] for a in data),time_s=max(e.simulation_time_s for e in planes),
            step=max(e.step_count for e in planes),position=data[0]['position'],
            trajectory=data[0]['trajectory'],trajectory_full=True,orientation_xyzw=data[0]['orientation_xyzw'],
            flight=dict(profile=profile,collision=getattr(failure[1] if failure else planes[0],'collision',None),
                        **measured_velocity(planes[0].drone_state),
                        valid_samples=sum(bool(s.valid) for e in planes for s in e.samples))))

    return snapshot,publish.capture


def save_fleet(folder,planes):
    with (folder/'observations.jsonl').open('w',encoding='utf-8') as obs:
        for i,e in enumerate(planes):
            with (folder/('trajectory.csv' if i==0 else f'trajectory_{i+1:02d}.csv')).open('w',newline='') as f:
                writer=csv.writer(f)
                writer.writerow(['x_m','y_m','z_m'])
                writer.writerows(e.trajectory_history)
            for sample in e.samples:
                row=dict(vars(sample),aircraft=i+1)
                obs.write(json.dumps(row,default=lambda x:x.tolist())+'\n')
