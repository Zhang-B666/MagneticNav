"""Each synchronized Webots robot owns its four motors and its own sensors."""
import os
from pathlib import Path
import sys
import traceback
import yaml

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
import worker
os.environ['WEBOTS_HOME']=str(worker.DELIVERY/'runtime/webots')
sys.path.insert(0,str(worker.DELIVERY/'runtime/webots/lib/controller/python'))
from guide_map.terrain import load_terrain
from quad_flight import QuadFlight
import forward_scene


if __name__=='__main__':
    folder=Path(sys.argv[1])
    number=int(sys.argv[2])
    run=folder/f'uav{number}'
    cfg=yaml.safe_load((run/'scenario.yaml').read_text(encoding='utf8'))
    terrain=load_terrain(cfg)
    volume=forward_scene.for_run(cfg,folder)
    bounds=tuple(float(a[k]) for a in (volume.x_m,volume.y_m,volume.z_m) for k in (0,-1))
    aircraft=QuadFlight(cfg,terrain,bounds,run)
    try:
        if cfg.get('_pair_run'):
            from pair_runtime import operate
            operate(folder,number,aircraft,cfg,volume)
        else:
            from pair_verify import mission
            mission(folder,number,aircraft,cfg,volume)
    except Exception:
        traceback.print_exc()
        if cfg.get('_pair_run'):
            worker.publish(folder,dict(state='FAILED',error=traceback.format_exc()[-3000:]))
        aircraft.robot.simulationQuit(1)
    finally:
        aircraft.close()
