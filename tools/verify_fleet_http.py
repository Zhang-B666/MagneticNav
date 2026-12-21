"""Windows loopback smoke check for managed workers nesting v2 planner jobs."""
import base64
import csv
import hashlib
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_runtime import LOCAL, ROOT, Service, children, prepare, wait


def verify(service):
    build = service.start()
    body = prepare(service)
    api = service.api
    base = f'http://127.0.0.1:{service.port}/api/'
    with LOCAL.open(base+'v3/templates/fleet.py',timeout=5) as res:
        source = res.read()
    assert source == (ROOT/'docs/多机观测共享示例.py').read_bytes()
    candidate = api('v2/library/source',dict(name='fleet.py',data=base64.b64encode(source).decode()))
    plugin = api('v2/library/register',dict(code=candidate['code'],entry='plan',mode='online'))
    assert plugin['protocol']=='PythonPlanner/v2' and plugin['sha256']==hashlib.sha256(source).hexdigest()
    assert any(a['id']==plugin['id'] for a in api('bench')['assets'])
    draft = body['draft']
    draft['drone']['tracking_speed_mps'] = 8
    draft.update(planner=plugin['id'],aircraft_count=2,
                 communication=dict(enabled=True,range_m=500,delay_ms=100,loss_pct=0,seed=42))
    assert api('forward/key',draft)['key']==body['field_key']
    api('validate',dict(draft,communication=dict(enabled=True,delay_ms=-1)),expected=422)
    api('start',body,expected=422)
    assert not list((service.root/'runs').glob('run_*'))
    body.update(trust_source=plugin['sha256'],verification_steps=80)
    identifier = api('start',body)['run_id']
    api('command',dict(run_id=identifier,command='pause'))
    initial = service.status(identifier,'PAUSED')
    assert initial['step']==0 and initial['communication']['delivered']==0
    pid = service.job(identifier)[1]
    planners = [p for p,name in children(pid).items() if name=='python.exe']
    assert len(planners)==2, planners
    endpoint = 'v3/runs/'+identifier+'/communication.csv'
    api(endpoint,expected=409)
    api('command',dict(run_id=identifier,command='resume'))
    result = service.status(identifier,'COMPLETED')
    wait(lambda: not children(pid),15)
    assert result['communication']['passed_to_planner'][0]>0
    with LOCAL.open(base+endpoint,timeout=5) as res:
        raw = res.read()
    assert raw == (service.root/'runs'/identifier/'communication.csv').read_bytes()
    rows = list(csv.DictReader(raw.decode().splitlines()))
    assert len(rows)==result['samples']
    assert sum(int(r['delivered_mask']).bit_count() for r in rows)==result['communication']['delivered']
    report = dict(build=build,workspace='isolated',source_sha256=plugin['sha256'],
                  invalid_delay_http=422,missing_consent_http=422,active_log_http=409,
                  paused_step=initial['step'],planner_children=len(planners),remaining_children=len(children(pid)),
                  state=result['state'],steps=result['step'],communication=result['communication'],
                  downloaded_csv_rows=len(rows),download_matches_archive=True)
    # A rejected second segment must preserve the valid first leg and its log.
    late = b"""def plan(position_m,bounds_m):
    x,y,z=position_m
    return [[x+3,y if x<bounds_m[0]+1 else bounds_m[3]+1,z]]
"""
    candidate = api('v2/library/source',dict(name='late.py',data=base64.b64encode(late).decode()))
    second = api('v2/library/register',dict(code=candidate['code'],entry='plan',mode='online'))
    body.update(draft=dict(draft,planner=second['id']),trust_source=second['sha256'])
    rejected = api('start',body)['run_id']
    partial = service.status(rejected,'FAILED')
    assert '边界' in partial['message'] and partial['step']>0, partial
    assert [a['state'] for a in partial['aircraft']]==['FAILED','STOPPED']
    folder = service.root/'runs'/rejected
    count = len((folder/'observations.jsonl').read_bytes().splitlines())
    assert count == partial['samples'] == len((folder/'communication.csv').read_bytes().splitlines())-1
    report['second_segment_rejected'] = dict(state=partial['state'],step=partial['step'],saved_samples=count)
    out = ROOT/'output/r21/fleet_http.json'
    out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(json.dumps(report,indent=2),encoding='utf8')
    print('PASS',json.dumps(report))


if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='r21_fleet_http_') as folder:
        service = Service(Path(folder))
        try:
            verify(service)
        finally:
            service.abort()
