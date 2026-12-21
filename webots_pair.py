"""Two synchronized controllers share one Webots clock and one frozen scene."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
import yaml

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
DELIVERY=ROOT.parent/'软著交付整理_20261029/Aeromag_Simulation_Handoff_20261029_v2'
WEBOTS=DELIVERY/'runtime/webots'


def validate(cfg,terrain):
    """Build the fixed survey partition. Do not mutate single-machine settings."""
    import world_collision
    if (cfg.get('_fleet_count')!=2 or not cfg.get('_quad') or not cfg.get('_collision')
            or cfg.get('_web_control')!='velocity_v2' or cfg.get('_web_flight_profile')!='stable_v1'
            or cfg['planner']['provider']!='fixed_lawnmower' or cfg.get('_web_survey_lines',0)<2):
        raise ValueError('Webots 双机仅支持两架同型号动力学拼装四旋翼、新版控制和至少两条固定测线')
    if cfg.get('_hover_check'):raise ValueError('定点试飞只支持单机')
    radius=world_collision.body_radius(cfg)
    cfg['_collision']['body_radius_m']=radius
    def extent(axis):
        span=float(axis[-1]-axis[0])
        margin=min(max(.025*span,1.),.2*span)
        if margin<max(2.,radius+cfg['drone']['waypoint_tolerance_m']):
            raise ValueError('测区边距无法容纳双机起降台与机体，请扩大测区')
        return float(axis[0]+margin),float(axis[-1]-margin)
    x=extent(terrain.x_m)
    y=np.linspace(*extent(terrain.y_m),cfg['_web_survey_lines'])
    if y[1]-y[0]<=2*(radius+cfg['drone']['waypoint_tolerance_m']):
        raise ValueError('Webots 双机测线间距无法容纳旋翼、探杆与到点误差，请减少测线')
    clearance=cfg['drone']['terrain_tracking_clearance_m']
    level=max(float(terrain.elevation_m.max())+clearance,float(cfg['drone']['initial_position_enu_m'][2]))
    grid=world_collision.Terrain(terrain.x_m,terrain.y_m,terrain.elevation_m)
    tasks=[]
    for lines in np.array_split(y,2):
        points=[[x[j%2],float(b),level] for i,b in enumerate(lines) for j in (i,i+1)]
        a,b,z=points[0]
        if tasks and b-tasks[0]['start'][1]<=4.:raise ValueError('双机起降台重叠，请扩大测区')
        highest=grid.max_box(a-2,a+2,b-2,b+2)
        if highest is None:raise ValueError('起降台超出测区')
        base=float(terrain.height_at(a,b))
        pad=max(cfg['drone']['launch_pad_height_m'],highest-base+.15)
        if base+pad+radius+.25>=z:raise ValueError('双机起降区域净空不足，请增加目标净空')
        tasks.append(dict(start=points[0],pad=pad,points=points,lines=lines.tolist()))
    cfg['_webots_pair']=dict(tasks=tasks,level_m=level,model=cfg['_quad']['model'])
    return cfg['_webots_pair']


def build_project(folder,shared,*,probe_only=False):
    import airframe,collision_webots,world_collision
    from generate_webots_world import build_world
    project=folder/'pair_project'
    world=project/'worlds'/'pair.wbt'
    prefix=None
    robots=[]
    for i,task in enumerate(shared['_webots_pair']['tasks'],1):
        run=folder/f'uav{i}'
        run.mkdir(exist_ok=True)
        cfg=copy.deepcopy(shared)
        cfg['drone'].update(initial_position_enu_m=task['start'],initial_altitude_mode='absolute',
                            launch_pad_height_m=task['pad'])
        cfg['planner'].update(y_lines_m=task['lines'],altitude_m=task['start'][2])
        cfg['_waypoints']=task['points']
        cfg['_pair_run']=not probe_only
        for sensor in cfg['magnetometers']:
            sensor['seed']=sensor.get('seed',31001)+(i-1)*1000
            sensor['sensor_id']=f"UAV{i:02d}_"+sensor['sensor_id']
        cfg['magnetometer']=cfg['magnetometers'][0]
        cfg['_web_run_dir']=str(run)
        cfg.pop('_fleet_count',None)
        world_collision.check_start(cfg)
        source=run/'scenario.yaml'
        source.write_text(yaml.safe_dump(cfg,allow_unicode=True),encoding='utf8')
        build_world(source,world,basic_timestep_ms=8)
        template=airframe.world(world.read_text(encoding='utf8'),cfg['_quad'],cfg['_web_control'])
        header,marker,robot=template.partition('DEF GUIDE_PAD Solid')
        if not marker:raise ValueError('Webots world has no launch pad')
        if prefix is None:prefix=header
        controller=f'pair_{i}'
        robot=(marker+robot).replace('GUIDE_PAD',f'GUIDE_PAD_{i}').replace('LAUNCH_PAD',f'LAUNCH_PAD_{i}')
        robot=robot.replace('无人机水平起降台',f'pad {i}').replace('ASSEMBLED_QUAD',f'PAIR_{i}')
        robot=robot.replace('Workbench X quad',f'UAV{i:02d}').replace('web_workbench',controller)
        robots.append(robot)
        out=project/'controllers'/controller
        out.mkdir(parents=True,exist_ok=True)
        (out/'runtime.ini').write_text('[python]\nCOMMAND = '+sys.executable+'\n',encoding='utf8')
        (out/(controller+'.py')).write_text(
            f'import runpy,sys\nsys.argv=["pair",{str(folder)!r},"{i}"]\n'
            f'runpy.run_path({str(ROOT/"pair_controller.py")!r},run_name="__main__")\n',encoding='utf8')
    template=prefix.replace('磁航无人机 / DJI Mavic 2 Pro','UAV01')+'\n'.join(robots)
    world.write_text(collision_webots.attach(template,shared,folder),encoding='utf8')
    return world


def launch(folder,cfg):
    from guide_map.terrain import load_terrain
    import forward_scene
    plan=validate(cfg,load_terrain(cfg))
    # Validate the frozen volume before starting either controller. Otherwise
    # a damaged field could terminate both before a Supervisor can quit.
    volume=forward_scene.for_run(cfg,folder)
    reach=max(float(np.linalg.norm(s.get('lever_arm_body_m',[0,0,0]))) for s in cfg['magnetometers'])
    if plan['level_m']+reach>volume.z_m[-1] or plan['level_m']-reach<volume.z_m[0]:
        raise ValueError('双机测量高度超出正演磁场，请重新生成磁场')
    del volume
    world=build_project(folder,cfg)
    exe=WEBOTS/'msys64/mingw64/bin/webots.exe'
    from runtime_guard import webots_port
    port=os.environ.get('AEROMAG_WEBOTS_PORT') or webots_port()
    print('Webots port',port,flush=True)
    code=subprocess.call([str(exe),'--batch','--mode=fast','--minimize','--no-rendering',
        '--stdout','--stderr',f'--port={port}',str(world)],cwd=folder,
        env=dict(os.environ,WEBOTS_HOME=str(WEBOTS)))
    result=json.loads((folder/'status.json').read_bytes())
    if result['state'] not in ('COMPLETED','FAILED','TIME_LIMIT','STOPPED'):
        raise RuntimeError(f'Webots 双机进程提前退出 {code}')
