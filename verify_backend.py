"""An explicitly bounded new test; it does not overwrite historical experiments."""
from urllib.request import urlopen,Request
import json,time
from pathlib import Path
URL='http://127.0.0.1:8766/api/'
def api(path,data=None):
    req=Request(URL+path,data=None if data is None else json.dumps(data).encode(),headers={'Content-Type':'application/json'})
    with urlopen(req,timeout=90) as r:return json.load(r)
b=api('bootstrap');c=b['config'];d=dict(earth_field=c['earth_field'],ore_bodies=c['ore_bodies'],geology=b['geology']['layers'],drone=c['drone'],planner='fixed_lawnmower',terrain_asset=None)
check=api('validate',d)
result=api('start',dict(draft=d,backend='kinematic',verification_steps=40))
out=Path(__file__).resolve().parent/'backend_verification.json'
report=dict(run_id=result['run_id'],new_test=True,backend='kinematic',magnetics='original SimPEG',planner='original fixed_lawnmower',validation=check)
for _ in range(90):
    status=api('run/'+result['run_id'])
    if status['state'] in ('FAILED','TIME_LIMIT','COMPLETED','STOPPED'):
        report['result']=status;report['passed']=status['state'] in ('TIME_LIMIT','COMPLETED') and status.get('step',0)>0;out.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps({'passed':report['passed'],'run_id':result['run_id'],'state':status['state'],'steps':status.get('step'),'samples':status.get('samples'),'error':status.get('error')},ensure_ascii=False));break
    time.sleep(2)
else:print('Verification still running:',result['run_id'])
