"""Isolated R20 Webots acceptance exercise using a frozen R19 urban scene."""
import argparse
import csv
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ.update(OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='2', MKL_NUM_THREADS='2')
SOURCE = 'run_c1acc0cddd44/'


def load_archive():
    for path in (ROOT/'output'/'qa_r19').glob('*.zip'):
        with zipfile.ZipFile(path) as archive:
            if SOURCE+'effective_config.json' not in archive.namelist():
                continue
            return {name:archive.read(SOURCE+name) for name in (
                'effective_config.json','field.npz','collision.npz','geology.yaml',
                'status.json','trajectory.csv')}
    raise FileNotFoundError('Missing R19 Zurich flight fixture')


def describe(status,raw,limits):
    trace=np.loadtxt(io.BytesIO(raw),delimiter=',',skiprows=1,ndmin=2)
    xy=trace[:,:2]
    dt=status['time_s']/max(1,len(trace)-1)
    speed=np.linalg.norm(np.diff(xy,axis=0),axis=1)/dt
    # Compare the middle 60% of the first eastbound survey strip, excluding
    # ramp-up, turns and the diagonal departure from the center.
    gate=(xy[:-1,0] > -.6*limits) & (xy[:-1,0] < .6*limits) & (abs(xy[:-1,1]+limits)<3.)
    cruise=speed[gate]
    return dict(state=status['state'],message=status.get('message'),seconds=status['time_s'],step=status['step'],
        samples=status.get('samples'),cruise_count=len(cruise),
        cruise_mean=float(np.mean(cruise)) if len(cruise) else None,
        cruise_sd=float(np.std(cruise)) if len(cruise) else None,
        max_speed=float(max(speed,default=0.)),lateral_peak=float(max(abs(xy[1:,1][gate]+limits),default=0.)),
        finish=trace[-1].tolist(),flight=status['flight'])


def prepare_fixture(folder,args,archive):
    config=json.loads(archive['effective_config.json'])
    for key in ('field.npz','collision.npz','geology.yaml'):
        (folder/key).write_bytes(archive[key])
    config.update(_web_run_dir=str(folder),_web_control=args.control)
    config['terrain']['path']=config['_collision']['path']=str(folder/'collision.npz')
    config['geology']['source']=str(folder/'geology.yaml')
    config.pop('_ground_path',None)
    config['drone'].update(tracking_speed_mps=args.speed,max_steps=args.steps)
    bounds=[-args.half_width,args.half_width]
    config['planner'].update(x_limits_m=bounds,y_limits_m=bounds,y_lines_m=bounds,speed_mps=args.speed)
    if args.quad:
        os.environ['AEROMAG_WORKSPACE']=str(folder)
        import server, studio_config, world_collision
        raw=json.loads((ROOT/'docs/机型预设/四旋翼物理试飞示例.json').read_bytes())
        raw['dynamics']['wind_mps'][1]=args.crosswind
        config['_web_airframe']['info']=raw
        studio_config.configure_instruments(config,dict(id='asset_000000000003',kind='vehicle',name=raw['name'],
            sha256='fixture',info=raw),server.finite,server.vector)
        config['_quad']=server.vehicle_physics(raw)
        config['_collision']['body_radius_m']=world_collision.body_radius(config)
        if args.hover:config['_hover_check']=True
    return config


def exercise(folder,args):
    archive=load_archive()
    if args.baseline:
        return describe(json.loads(archive['status.json']),archive['trajectory.csv'],194.75)
    config=prepare_fixture(folder,args,archive)
    if args.generic:
        # Exercise plain sparse 3-D waypoints without fixed-line climb logic.
        config.pop('_web_survey_lines')
    scenario=folder/'scenario.yaml'
    scenario.write_text(yaml.safe_dump(config,allow_unicode=True,sort_keys=False),encoding='utf8')
    process=subprocess.run([sys.executable,'-B',str(ROOT/'worker.py'),'launch',str(scenario)],
        cwd=ROOT,capture_output=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if process.returncode:
        print(process.stdout[-2000:].decode('utf8','replace'),process.stderr[-2000:].decode('utf8','replace'))
    status=json.loads((folder/'status.json').read_bytes())
    if 'flight' not in status:raise RuntimeError(str(status.get('error',status.get('state'))))
    if args.hover:return status
    command=json.loads((folder/'flight_commands.jsonl').read_text(encoding='utf8').splitlines()[0])
    print('executed speed',command['speed_mps'],flush=True)
    return describe(status,(folder/'trajectory.csv').read_bytes(),args.half_width)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--control',choices=['stock_v1','velocity_v2'],default='velocity_v2')
    parser.add_argument('--speed',type=float,default=5.)
    parser.add_argument('--half-width',type=float,default=194.75)
    parser.add_argument('--steps',type=int,default=100000)
    parser.add_argument('--quad',action='store_true')
    parser.add_argument('--baseline',action='store_true')
    parser.add_argument('--crosswind',type=float,default=0.)
    parser.add_argument('--hover',action='store_true')
    parser.add_argument('--generic',action='store_true')
    args=parser.parse_args()
    if (args.hover or args.crosswind) and not args.quad:
        parser.error('--hover and --crosswind require --quad')
    with tempfile.TemporaryDirectory(dir=ROOT/'output',prefix='r20-control-') as tmp:
        print(tmp,flush=True)
        result=exercise(Path(tmp),args)
        print(json.dumps(result,ensure_ascii=False,allow_nan=False),flush=True)
        if args.hover:
            assert result['state']=='COMPLETED'
            collision=result['flight']['collision']
            assert collision['takeoff_segments']>0 and collision['native_triangles']>0
            assert collision['segments']==result['step'] and result['time_s']>=5. and not collision['event']
        else:
            assert result['state'] in ('COMPLETED','TIME_LIMIT') and not result['flight']['collision']['event']
            assert result['samples']==result['flight']['valid_samples']>0
            if args.steps==100000:assert result['state']=='COMPLETED'
            if not args.baseline:assert result['flight']['control_version']==args.control
            if (not args.baseline and not args.generic and args.control=='velocity_v2' and args.speed==5
                    and args.half_width==194.75 and not args.crosswind and args.steps==100000):
                assert result['cruise_count']>0 and abs(result['cruise_mean']-5)<.25
                assert result['flight']['error_m']<.6 and result['flight']['collision']['minimum_clearance_m']>0
