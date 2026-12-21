import base64
import json
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError


def api(path, body=None):
    try:
        request = Request('http://127.0.0.1:18436/api/'+path, data=None if body is None else json.dumps(body).encode())
        with urlopen(request,timeout=120) as response:
            return json.load(response)
    except HTTPError as error:
        raise ValueError(json.load(error)['error']) from error


def verify(payload, terrain=None):
    boot = api('bootstrap')
    import os, hashlib
    workspace = Path(os.environ.get('AEROMAG_WORKSPACE','output/qa_r13')).resolve()
    assert workspace.name=='qa_r13'
    assert boot['workspace_id']==hashlib.sha256(str(workspace).lower().encode()).hexdigest()
    cfg = boot['config']
    kit = json.loads(Path('docs/机型预设/M350_MagArrow_II.json').read_bytes())
    kit['assembly'].update(payload_kg=payload,offset=[0,0,-.42],mount='belly')
    kit.update(name='Rigid test '+str(payload),dynamics=dict(mode='rigid_quad_v1',accept_estimates=True,
        max_thrust_n=40,max_rpm=6500,torque_arm_m=.025,payload_center_m=[0,0,-.42]))
    report = api('vehicles/resolve',kit)
    assert abs(report['mass_kg']-6.47-payload)<1e-6
    asset = api('upload',dict(name='quad.json',kind='vehicle',data=base64.b64encode(json.dumps(kit).encode()).decode()))
    draft = dict(workbench=10, vehicle_asset=asset['id'],earth_field=cfg['earth_field'],ore_bodies=cfg['ore_bodies'],
                 geology=boot['geology']['layers'],drone=cfg['drone'],planner='fixed_lawnmower',terrain_asset=terrain)
    if terrain:
        draft['drone']['initial_position_enu_m']=[0,0,100]
        draft['ore_bodies'][0]['center_enu_m']=[0,0,-60]
    run = api('start',dict(draft=draft,backend='webots',verification_steps=160))
    folder = workspace/'runs'/run['run_id']
    print(folder,flush=True)
    for index in range(180):
        status = api('run/'+run['run_id'])
        if status['state'] in ('TIME_LIMIT','FAILED','STOPPED','COMPLETED'):
            print(status['state'],status.get('error'),status.get('step'),status.get('samples'),status.get('position'),status.get('flight'),flush=True)
            assert status['state'] in ('TIME_LIMIT','COMPLETED') and status['step']==160
            manifest = json.loads((folder/'physics_manifest.json').read_bytes())
            assert manifest['digest']==report['digest']
            assert abs(manifest['loaded']['mass_kg']-report['mass_kg'])<1e-5
            assert status['flight']['physics_digest']==manifest['digest']
            assert status['samples']>0 and status['flight']['valid_samples']==status['samples']
            return
        time.sleep(1)
    raise TimeoutError(folder)


if __name__=='__main__':
    verify(float(sys.argv[1]),sys.argv[2] if len(sys.argv)>2 else None)
