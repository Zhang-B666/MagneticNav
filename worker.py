"""Single owner of engine clock and command handling. No UI-triggered GP snapshot."""
import csv, json, os, subprocess, sys, time, traceback, zlib
from pathlib import Path
ROOT=Path(__file__).resolve().parent
DELIVERY=ROOT.parent/'软著交付整理_20261029/Aeromag_Simulation_Handoff_20261029_v2'
ENGINE=ROOT.parent/'SECON_GGIPP_20261029/simulation-platform/platform/engine';os.environ['GUIDE_MAP_PROJECT_ROOT']=str(ENGINE)
os.environ.setdefault('OPENBLAS_NUM_THREADS','1');os.environ.setdefault('OMP_NUM_THREADS','4');sys.dont_write_bytecode=True
sys.path[:0]=[str(ROOT),str(ENGINE/'src'),str(ENGINE/'scripts')]
import yaml
from guide_map.config import load_config
from flight_execution import FlightPathError, LEGACY_PROFILE, STABLE_PROFILE, StableWebotsFlight, measured_velocity
import world_collision

from runtime_guard import write_json, read_json, webots_port

def publish(folder,value):
    value['updated_at']=time.time()
    write_json(folder/'status.json', value)

def archive_online(folder,engine,grid):
    # Persist exactly the engine's scheduled snapshot. Never fit on a UI request.
    out=folder/'online_maps'
    out.mkdir(exist_ok=True)
    row=dict(step=engine.step_count, time_s=engine.simulation_time_s,
             samples=len(engine.samples),map=grid)
    temp=out/'writing.tmp'
    temp.write_bytes(zlib.compress(json.dumps(row,allow_nan=False,separators=(',',':')).encode(),1))
    temp.replace(out/('%012d.zlib' % engine.step_count))

def display_trajectory(points, position):
    """Bound the status payload while keeping the start and current position."""
    limit = 5000
    count = len(points)
    if count >= limit:
        points = [points[i * (count - 1) // (limit - 2)] for i in range(limit - 1)]
    if points[-1] != position:
        return [*points, position]
    return points

def field_comparison(field, frame):
    """Sample the run's forward field on the GP display grid, for display only."""
    import numpy as np
    import forward_scene
    truth = forward_scene.comparison_anomaly(field,frame.x_m,frame.y_m,frame.altitude_m)
    finite = truth[np.isfinite(truth)]
    if not finite.size:
        return None
    return dict(height=float(frame.altitude_m), limit_nt=max(1, int(np.ceil(np.abs(finite).max()))),
                x=frame.x_m.tolist(), y=frame.y_m.tolist(), source='simpeg_forward_field',component='total_minus_background',
                values=[[float(v) if np.isfinite(v) else None for v in row] for row in truth])

def verify_backend(cfg, *, controller=False):
    backend=cfg['_web_backend']
    if backend not in ('webots','kinematic') or cfg['drone'].get('backend',backend)!=backend:
        raise ValueError('飞行后端和实验配置不一致，已拒绝启动')
    if cfg.get('_fleet_count'):
        if controller and backend!='kinematic':
            raise ValueError('Webots 双机只能从共享物理世界启动，已拒绝运动学替代')
        if not cfg.get('_collision'):
            raise ValueError('编队任务缺少冻结的三维碰撞场景')
    if cfg.get('_hover_check'):
        if backend!='webots' or cfg.get('_fleet_count') or not cfg.get('_quad'):
            raise ValueError('定点试飞只支持一架已配置动力学的 Webots 四旋翼')
        if not cfg.get('_collision'):
            raise ValueError('悬停试飞缺少冻结的三维碰撞场景')
        world_collision.check_start(cfg)
    if cfg.get('_collision') and Path(cfg['_collision']['path']).resolve()!=Path(cfg['terrain']['path']).resolve():
        raise ValueError('地形路径与冻结碰撞场景不一致')


def hover_probe(flight,guard):
    """Inspect take-off, then the stabilized five-second hover interval."""
    import math
    def check(state,takeoff=False):
        # The craft starts on its launch pad. Check swept terrain and scene
        # geometry throughout ascent, then require zero native contacts aloft.
        event=guard.test(state,None if takeoff else flight)
        if event:
            kind,index,message=event
            guard.report['event']=dict(kind=kind,object_id=index,time_s=float(state.timestamp_s),
                position=guard.last,message=message,phase='takeoff' if takeoff else 'hover')
            raise FlightPathError(message+f'，已终止悬停试飞（{state.timestamp_s:.3f} 秒）')
        if flight.flight_failed:raise FlightPathError(flight.failure_reason)
    flight.takeoff_guard=check
    try:state=flight.reset()
    finally:flight.takeoff_guard=None
    check(state)
    guard.report['takeoff_segments']=guard.report['segments']
    guard.report['segments']=0
    errors=[]
    for _ in range(math.ceil(5/flight.control_timestep_s)):
        state=flight.step()
        check(state)
        if state.timestamp_s>=2.5:
            errors.append(math.dist(state.position_world_m,flight.initial_position))
    peak=max(errors)
    return dict(state='COMPLETED' if peak<=.5 else 'FAILED',hover_check=True,
        time_s=float(state.timestamp_s),step=guard.report['segments'],
        flight=dict(flight.execution_status(),collision=guard.report,**measured_velocity(state)),
        message=f'定点悬停 5 秒 · 后半段最大位置偏差 {peak:.3f} 米（阈值 0.5 米）')


def run_engine(path, publish=publish):
    cfg=load_config(path);folder=Path(cfg['_web_run_dir']);engine=None
    fc_mode=cfg['planner']['provider']=='fc_ipp_concurrent'
    try:
        verify_backend(cfg,controller=True)
        if cfg['_web_backend']=='webots':
            webots=DELIVERY/'runtime/webots';os.environ['WEBOTS_HOME']=str(webots);sys.path.insert(0,str(webots/'lib/controller/python'))
        if cfg.get('_hover_check'):
            from guide_map.terrain import load_terrain
            from quad_flight import QuadFlight
            from collision_webots import verify_loaded
            from types import SimpleNamespace
            guard=world_collision.Guard(cfg)
            flight=QuadFlight(cfg,load_terrain(cfg),None,folder)
            try:
                verify_loaded(SimpleNamespace(collision=guard.report,drone=flight),folder)
                publish(folder,hover_probe(flight,guard))
            except Exception as error:
                publish(folder,dict(state='FAILED',hover_check=True,message=str(error),
                    flight=dict(collision=guard.report),error=traceback.format_exc()[-3000:]))
            finally:
                flight.robot.simulationQuit(0)
                flight.close()
            return
        from guide_map import engine as engine_module
        if cfg.get('_forward'):
            import forward_scene
            volume=forward_scene.for_run(cfg,folder)
            def prepared(config,terrain,**settings):
                config['field_volume']=cfg['_forward']['grid']
                return volume
            engine_module.build_field_volume=prepared
        elif cfg.get('_ground_path'):
            from guide_map.terrain import load_terrain
            from guide_map.magnetics import build_field_volume
            bare=load_terrain(dict(cfg,terrain=dict(cfg['terrain'],path=cfg['_ground_path'])))
            def magnetic_ground(config,terrain,**settings):
                return build_field_volume(config,bare,**settings)
            engine_module.build_field_volume=magnetic_ground
        if fc_mode:
            from fc_ipp_webots import FCIPPFlightPlanner, FCIPPMapView
            engine_module.create_planner=lambda config, runtime, terrain: FCIPPFlightPlanner(config,terrain)
            engine_module.create_estimated_map_provider=lambda config,runtime: FCIPPMapView(lambda: engine.planner)
        if cfg.get('_web_external_planner'):
            from planner_bridge import load_external
            info=cfg['_web_external_planner']
            factory=engine_module.create_planner
            def choose(config,runtime,terrain):
                if config['planner']['provider'].startswith('plugin_'):
                    return load_external(config.get('_web_external_planner',info),config,terrain)
                return factory(config,runtime,terrain)
            engine_module.create_planner=choose
        publish(folder,dict(state='PREPARING',message='已加载正演磁场，正在初始化飞行与规划器' if cfg.get('_forward') else '正在初始化磁场、飞行与规划器'))
        if cfg.get('_fleet_count'):
            from fleet_run import run
            return run(cfg,folder,publish)
        engine_class=engine_module.SimulationEngine
        if cfg.get('_web_survey_lines'):
            from route_domain import SurveyEngine
            engine_class=SurveyEngine
        if cfg.get('_web_external_planner',{}).get('origin'):
            from route_domain import TerrainRouteEngine
            engine_class=TerrainRouteEngine
        if cfg.get('_quad'):
            class ProbeVolumeEngine(engine_class):
                def _ensure_safe_flight_altitude(self):
                    import math
                    super()._ensure_safe_flight_altitude()
                    reach=max(math.dist(sensor['lever_arm_body_m'],[0,0,0]) for sensor in self.config['magnetometers'])
                    field=self.config['field_volume']
                    low,high,step=field['z_range_m']
                    clearance=self.config['drone']['terrain_tracking_clearance_m']
                    floor=float(self.terrain.elevation_m.min())+clearance-reach-2
                    ceiling=float(self.terrain.elevation_m.max())+clearance+reach+2
                    low=min(low,floor)
                    levels=math.ceil((max(high,ceiling)-low)/step)
                    if levels>256:raise ValueError('高程范围过大，请裁剪测区')
                    field['z_range_m']=[low,low+levels*step,step]
            engine_class=ProbeVolumeEngine
        engine=engine_class(cfg,magnetic_backend='simpeg',drone_backend=cfg['_web_backend'])
        world_collision.install(engine)
        profile=cfg.get('_web_flight_profile',LEGACY_PROFILE) if cfg['_web_backend']=='webots' else 'kinematic'
        if profile==STABLE_PROFILE:
            original_factory=engine_module.create_drone_environment
            def create_stable_flight(config,terrain,_backend):
                field=engine.field_volume
                bounds=tuple(float(axis[index]) for axis in (field.x_m,field.y_m,field.z_m) for index in (0,-1))
                if cfg.get('_quad'):
                    from quad_flight import QuadFlight
                    return QuadFlight(config,terrain,bounds,folder)
                return StableWebotsFlight(config,terrain,bounds,folder)
            engine_module.create_drone_environment=create_stable_flight
            try:engine.prepare()
            finally:engine_module.create_drone_environment=original_factory
        else:engine.prepare()
        if cfg.get('_collision') and cfg.get('_web_backend')=='webots':
            from collision_webots import verify_loaded
            verify_loaded(engine,folder)
        # Keep the request and the actual, post-prepare parameters separate.
        effective = dict(engine.config)
        if cfg.get('_web_backend') in ('webots','kinematic'):
            effective['_flight_model_scope']=dict(
                model='Mavic2Pro.proto' if cfg['_web_backend']=='webots' else 'kinematic_yaw_only',
                vehicle_specific_calibration=False, assembly_drives_dynamics=False,
                sensor_mount='rigid_body_offset', sensor_parameters='magnetometers')
        if cfg.get('_quad'):
            effective['_flight_model_scope'].update(model=cfg['_quad']['model'],assembly_drives_dynamics=True,
                loaded=engine.drone.loaded,physics_digest=cfg['_quad']['digest'])
        effective['mapping'] = dict(effective['mapping'],provider=(
            'fc_ipp_online_gp' if fc_mode else cfg['mapping']['provider']))
        effective['_runtime_components'] = dict(planner=type(engine.planner).__name__,
            mapper=type(engine.estimated_map).__name__,flight=type(engine.drone).__name__)
        (folder/'effective_config.json').write_text(json.dumps(effective,ensure_ascii=False,
            default=lambda v: v.tolist() if hasattr(v,'tolist') else str(v),allow_nan=False),encoding='utf-8')
        engine.start()
        from observation_map import instrumented
        from motion_stream import MotionStream
        publish=MotionStream(instrumented(publish,[engine]),[engine])
        fc=engine.planner if fc_mode else None
        def flight_status():
            if profile==STABLE_PROFILE:
                status=engine.drone.execution_status()
            else:status=dict(profile=profile)
            status.update(measured_velocity(engine.drone_state))
            if engine.state in ('COMPLETED','FAILED','TIME_LIMIT'):
                status['valid_samples']=sum(bool(sample.valid) for sample in engine.samples)
            if hasattr(engine,'collision'):status['collision']=engine.collision
            return status
        last_publish=0;sequence=None;points=[engine.drone_state.position_world_m.tolist()];paused=False;map_cache=None
        comparison=None
        ui_hz=float(cfg['visualization'].get('ui_hz',8));map_hz=max(.2,float(cfg['visualization'].get('map_hz',1)))
        map_interval=max(1,round(1/engine.drone.control_timestep_s/ui_hz))*max(1,round(ui_hz/map_hz))
        # Only the legacy display interpolation triangulates all historical samples.
        # Throttle those extra display frames, never GP updates or sensor acquisition.
        display_only = cfg['mapping']['provider']=='observed_samples' and not fc_mode
        next_linear_frame = map_interval
        while engine.state not in ('COMPLETED','FAILED','TIME_LIMIT'):
            changed=False
            command_path=folder/'command.json'
            if command_path.exists():
                try:
                    cmd=read_json(command_path)
                    if cmd['sequence']!=sequence:
                        with (folder/'commands.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps({**cmd,'sim_time_s':engine.simulation_time_s})+'\n')
                        sequence=cmd['sequence'];action=cmd['command']
                        if action=='stop':
                            engine.pause()
                            position=engine.drone_state.position_world_m.tolist()
                            publish(folder,dict(state='STOPPING',time_s=engine.simulation_time_s,step=engine.step_count,position=position,trajectory=display_trajectory(points,position),trajectory_full=True,flight=flight_status(),message='正在保存飞行轨迹与磁测记录'))
                            break
                        if action=='pause':engine.pause();paused=True
                        if action=='resume':
                            engine.start();paused=False
                            if fc:fc.resume_clock()
                        changed=True
                except (FileNotFoundError,json.JSONDecodeError,PermissionError):pass
            if paused and not changed:
                time.sleep(.08)
                continue
            if not paused:
                if fc:fc.pace(engine)
                before=engine.step_count
                try:engine.advance()
                except FlightPathError as error:
                    engine.drone.failure_reason=str(error)
                    engine.state='FAILED'
                if fc and engine.state=='RUNNING':fc.tick(engine)
                if engine.step_count!=before:
                    publish.capture()
                    if engine.step_count%8==0:points.append(engine.drone_state.position_world_m.tolist())
                    due = engine.step_count%map_interval==0
                    if display_only:
                        due = engine.step_count >= next_linear_frame or engine.state in ('COMPLETED','TIME_LIMIT')
                        if due:next_linear_frame=engine.step_count+map_interval*(1+len(engine.samples)//2048)
                    if engine.state!='FAILED' and due:
                        frame=engine.estimated_map.snapshot(engine.map_altitude_m,engine.simulation_time_s)
                        map_cache=dict(x=frame.x_m.tolist(),y=frame.y_m.tolist(),height=frame.altitude_m,values=[[float(v) if bool(ok) else None for v,ok in zip(row,mask)] for row,mask in zip(frame.mean_nt,frame.valid_mask)],source='online_gp' if fc_mode or cfg['mapping']['provider']=='sgp' else 'observed_samples',metadata=frame.metadata)
                        if display_only:map_cache['sample_count']=len(engine.samples)
                        archive_online(folder,engine,map_cache)
                        if fc and frame.valid_mask.any() and (
                            comparison is None or comparison['height'] != frame.altitude_m
                            or comparison['x'] != map_cache['x'] or comparison['y'] != map_cache['y']
                        ):
                            comparison=field_comparison(engine.field_volume,frame)
                elif getattr(engine.planner,'planning_pending',False):time.sleep(.01)
            if engine.state not in ('COMPLETED','FAILED','TIME_LIMIT') and (changed or time.monotonic()-last_publish>.4):
                s=engine.drone_state
                external=cfg.get('_web_external_planner')
                algorithm=external['name'] if external else engine.algorithm_status
                if fc:
                    telemetry=fc.status_data()
                    algorithm=f"并行 FC-IPP · {telemetry['phase']} · 发布 {telemetry['publications']} · 地图 v{telemetry.get('version',0)}"
                position=s.position_world_m.tolist()
                message=getattr(engine.drone,'failure_reason','') or ('固定测线飞行中 · 磁测成图按有效读数更新' if cfg['planner']['provider']=='fixed_lawnmower' else '在线规划 · 仅接收允许的观测输入')
                status=dict(state=engine.state,time_s=engine.simulation_time_s,step=engine.step_count,position=position,
                    orientation_xyzw=s.orientation_world_xyzw.tolist(),trajectory=display_trajectory(points,position),
                    trajectory_full=True,samples=len(engine.samples),algorithm=algorithm,map=map_cache,comparison=comparison,
                    fc_ipp=fc.status_data() if fc else None,flight=flight_status(),message=message)
                if paused:status.update(pause_sequence=sequence,message='飞行已暂停，保留当前进度')
                publish(folder,status)
                last_publish=time.monotonic()
        terminal=engine.state if engine.state in ('COMPLETED','FAILED','TIME_LIMIT') else 'STOPPED'
        # Raw records are exported without invoking the GP provider's mutating snapshot().
        with (folder/'trajectory.csv').open('w',newline='',encoding='utf-8') as f:
            w=csv.writer(f);w.writerow(['x_m','y_m','z_m']);w.writerows(engine.trajectory_history)
        with (folder/'observations.jsonl').open('w',encoding='utf-8') as f:
            for sample in engine.samples:
                f.write(json.dumps({k:v.tolist() if hasattr(v,'tolist') else v for k,v in vars(sample).items()},default=str)+'\n')
        if profile==STABLE_PROFILE:
            with (folder/'flight_tracking.jsonl').open('w',encoding='utf-8') as f:
                for sample in engine.drone.telemetry:
                    f.write(json.dumps(sample,allow_nan=False)+'\n')
        position=engine.drone_state.position_world_m.tolist()
        score=None
        score_error=None
        if fc and terminal in ('COMPLETED','TIME_LIMIT'):
            try:
                from types import SimpleNamespace
                import numpy as np
                final_map=fc.score_after_flight(engine)
                grid=SimpleNamespace(x_m=np.asarray(final_map['x']),y_m=np.asarray(final_map['y']),
                                     altitude_m=final_map['height'])
                reference=field_comparison(engine.field_volume,grid)
                if not reference: raise ValueError("评分平面没有有效参考值")
                score=dict(map=final_map,comparison=reference)
            except Exception as exc:
                traceback.print_exc()
                score_error=str(exc) or type(exc).__name__
        publish(folder,dict(state=terminal,orientation_xyzw=engine.drone_state.orientation_world_xyzw.tolist(),final_score=score,score_error=score_error,time_s=engine.simulation_time_s,step=engine.step_count,samples=len(engine.samples),trajectory=display_trajectory(points,position),trajectory_full=True,position=position,map=map_cache,comparison=comparison,fc_ipp=fc.status_data() if fc else None,flight=flight_status(),message=getattr(engine.drone,'failure_reason','') or '任务结束，原始记录已保存',output_dir=str(folder)))
        if cfg['_web_backend']=='webots':engine.drone.robot.simulationQuit(0)
    except Exception:
        traceback.print_exc();publish(folder,dict(state='FAILED',error=traceback.format_exc()[-6000:]))
        if engine and getattr(engine,'drone',None) and hasattr(engine.drone,'robot'):engine.drone.robot.simulationQuit(1)
    finally:
        if engine:engine.close()

def launch(path):
    cfg=load_config(path)
    verify_backend(cfg)
    if cfg['_web_backend']=='kinematic':return run_engine(path)
    folder=Path(cfg['_web_run_dir']);publish(folder,dict(state='BUILDING_WORLD',message='正在按当前场景生成独立 Webots 世界'))
    if cfg.get('_fleet_count',1)>1:
        import webots_pair
        return webots_pair.launch(folder,cfg)
    from generate_webots_world import build_world
    world=folder/'webots_project/worlds/scene.wbt';build_world(path,world,basic_timestep_ms=8)
    template=world.read_text(encoding='utf-8')
    if cfg.get('_quad'):
        from airframe import world as quad_world
        template=quad_world(template,cfg['_quad'],cfg.get('_web_control'))
    else:
        template=template.replace('controller "magnetic_uav"','controller "web_workbench"')
    if cfg.get('_collision'):
        from collision_webots import attach
        template=attach(template,cfg,folder)
    world.write_text(template,encoding='utf-8')
    controller=folder/'webots_project/controllers/web_workbench';controller.mkdir(parents=True,exist_ok=True)
    (controller/'runtime.ini').write_text('[python]\nCOMMAND = '+sys.executable+'\n',encoding='utf-8')
    (controller/'web_workbench.py').write_text('import runpy,sys\nsys.argv='+repr([str(ROOT/'worker.py'),'controller',str(path)])+'\nrunpy.run_path('+repr(str(ROOT/'worker.py'))+',run_name="__main__")\n',encoding='utf-8')
    exe=DELIVERY/'runtime/webots/msys64/mingw64/bin/webots.exe'
    env=dict(os.environ,WEBOTS_HOME=str(DELIVERY/'runtime/webots'))
    port=os.environ.get('AEROMAG_WEBOTS_PORT') or webots_port()
    print('Webots port',port,flush=True)
    code=subprocess.call([str(exe),'--batch','--mode=fast','--minimize','--no-rendering','--stdout','--stderr',f'--port={port}',str(world)],env=env,cwd=folder)
    if code:
        # The controller has the useful diagnosis. The launcher only sees the exit code.
        status=json.loads((folder/'status.json').read_bytes())
        if status.get('state')=='FAILED' and status.get('error'):
            print(status['error'],flush=True)
            raise SystemExit(code)
        raise RuntimeError('Webots exit code '+str(code))

if __name__=='__main__':
    if sys.argv[-1]=='--managed' and sys.stdin.buffer.read(1)!=b'1':
        raise SystemExit(1)
    try:
        if sys.argv[1]=='launch':launch(Path(sys.argv[2]))
        else:run_engine(Path(sys.argv[2]))
    except Exception:
        traceback.print_exc();cfg=load_config(sys.argv[2]);publish(Path(cfg['_web_run_dir']),dict(state='FAILED',error=traceback.format_exc()[-5000:]));raise
