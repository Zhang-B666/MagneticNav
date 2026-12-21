"""Two synchronized Webots controllers in one ENU world."""
import json, os, subprocess, sys, traceback
from pathlib import Path
import numpy as np
import yaml

def fly(root,i):
    import server as s
    os.environ['WEBOTS_HOME']=str(s.DELIVERY/'runtime/webots')
    sys.path.insert(0,str(s.DELIVERY/'runtime/webots/lib/controller/python'))
    from guide_map.drone import WebotsDroneEnvironment
    from guide_map.models import TrajectoryCommand
    root=Path(root)
    print("engine ready")
    cfg=yaml.safe_load((root/'scenario.yaml').read_bytes())
    terrain=s.load_terrain(cfg)
    routes=np.load(root/'routes.npz')
    path=routes[str(i)]
    terrain.elevation_m[:]=routes["top"]
    cfg["drone"]["initial_position_enu_m"]=path[0,:3].tolist()
    cfg["drone"]["launch_pad_height_m"]=float(routes["pad"][i])
    cfg["drone"]["takeoff_timeout_s"]=105.
    drone=WebotsDroneEnvironment(cfg,terrain)
    print("bound")
    bot=drone.robot
    try:
        print("reset")
        state=drone.reset()
        drone.set_trajectory(TrajectoryCommand(path[0:1,:3],speed_mps=cfg["survey"]["speed"]))
        (root/f"ready{i}").touch()
        count=int(cfg["survey"]["count"])
        while not all((root/f"ready{k}").exists() for k in range(count)):
            if bot.getTime()>120:raise RuntimeError('双机起飞超时')
            state=drone.step()
        if i==0:
            (root/'epoch.tmp').write_text(str(bot.getTime()+1))
            (root/'epoch.tmp').replace(root/'epoch')
        while not (root/'epoch').exists():state=drone.step()
        epoch=float((root/'epoch').read_text())
        while bot.getTime()<epoch:state=drone.step()
        drone.set_trajectory(TrajectoryCommand(path[1:,:3],speed_mps=cfg["survey"]["speed"]))
        trace=[]
        until=min(1600.,max(240.,float(routes['duration'])*6))
        arrived=False
        while len(trace)<=round(until*2):
            now=bot.getTime()-epoch
            if now>=.5*len(trace)-1e-6:
                trace.append([now,*state.position_world_m,*state.orientation_world_xyzw])
            if drone.flight_failed:raise RuntimeError(drone.failure_reason)
            if not arrived and drone.is_complete():
                arrived=True
                (root/f'arrived{i}').write_text(str(now))
            if arrived and all((root/f'arrived{k}').exists() for k in range(count)):break
            state=drone.step()
        np.save(root/f"track{i}.npy",np.array(trace))
        (root/f"done{i}").touch()
        if i==0:
            while not all((root/f"done{k}").exists() for k in range(count)):drone.step()
            bot.simulationQuit(0)
        else:
            while bot.step(drone.control_step_ms)!=-1:pass
    except Exception:
        (root/f"error{i}.txt").write_text(traceback.format_exc(),encoding='utf8')
        bot.simulationQuit(1)

def execute(s,folder,paths,v,speed,duration):
    from generate_webots_world import build_world
    world=folder/'webots_project/worlds/team.wbt'
    build_world(folder/'scenario.yaml',world,basic_timestep_ms=8)
    content=world.read_text(encoding='utf8').split("DEF GUIDE_PAD Solid")[0]
    top=np.array(v.get('surface',v['z']))
    if 'surface' in v:
        import re
        content=re.sub(r'(DEF GUIDE_COLLISION_DEM ElevationGrid\s*\{\s*height\s*\[)[^\]]+',
              lambda m:m[1]+' '.join(f'{h:.6f}' for h in (top+v["collision_offset"]).flat),content)
    from scipy.interpolate import RegularGridInterpolator
    roof=RegularGridInterpolator((v['y'],v['x']),top)
    pads=[]
    for i,p in enumerate(paths):
        e,n,h=p[0,:3]
        floor=roof([[n,e]])[0]
        high=roof([[n+j,e+k] for j in (-1,0,1) for k in (-1,0,1)]).max()
        pad=max(1.5,high-floor+.5)
        if floor+pad+1>=h:raise ValueError('起飞点附近起伏过大')
        pads.append(pad)
        name='磁航无人机 / DJI Mavic 2 Pro' if not i else 'UAV 02'
        content+=f"""
Solid {{
 translation {e} {n} {floor+pad/2}
 children [ Shape {{ geometry DEF PAD{i} Box {{ size 2 2 {pad} }} }} ]
 boundingObject USE PAD{i}
 name "Platform {i}"
 locked TRUE
}}
Mavic2Pro {{
 translation {e} {n} {floor+pad+.1}
 name "{name}"
 controller "wing{i}"
 supervisor TRUE
 synchronization TRUE
 cameraSlot []
}}
"""
        target=world.parent.parent/'controllers'/f'wing{i}'
        target.mkdir(parents=True)
        (target/'runtime.ini').write_text('[python]\nCOMMAND = '+sys.executable+'\n',encoding='utf8')
        (target/f'wing{i}.py').write_text(f"""import sys, traceback
log=open({str(folder/f'wing{i}.log')!r},'w',encoding='utf8',buffering=1)
sys.stderr=sys.stdout=log
print("loading controller")
sys.path.insert(0,{str(s.ROOT)!r})
try:
    from team_world import fly
    print("starting")
    fly({str(folder)!r},{i})
except Exception:
    traceback.print_exc()
""",encoding='utf8')
    world.write_text(content,encoding='utf8')
    np.savez(folder/'routes.npz',top=top,pad=pads,duration=duration,**{str(i):p for i,p in enumerate(paths)})
    home=s.DELIVERY/'runtime/webots'
    exe=home/'msys64/mingw64/bin/webots.exe'
    with (folder/'world.log').open('w',encoding='utf8') as out:
        proc=subprocess.run([str(exe),'--batch','--mode=fast','--minimize','--no-rendering','--stdout','--stderr','--port=29841',str(world)],
             cwd=folder,env=dict(os.environ,WEBOTS_HOME=str(home)),stdout=out,stderr=subprocess.STDOUT,timeout=600)
    if proc.returncode or not all((folder/f"done{i}").exists() for i in range(len(paths))):
        raise ValueError("Webots 未完成同场测线，详见任务目录 world.log")
    tracks=[np.load(folder/f'track{i}.npy') for i in range(len(paths))]
    return [q[:min(map(len,tracks))] for q in tracks]
