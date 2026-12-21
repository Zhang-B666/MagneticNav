from urllib.request import urlopen,Request
from pathlib import Path
import json,base64,time
ROOT=Path(__file__).resolve().parent
def api(path,data=None):
    req=Request('http://127.0.0.1:8766/api/'+path,data=None if data is None else json.dumps(data).encode(),headers={'Content-Type':'application/json'})
    with urlopen(req,timeout=90) as r:return json.load(r)
code=api('upload',dict(name='planner_adapter_example.py',kind='adapter_code',data=base64.b64encode((ROOT/'dist/planner_adapter_example.py').read_bytes()).decode()))
p=api('plugin',dict(code_asset=code['id'],manifest=dict(name='航点接口运行检查（非研究算法）',protocol='PlannerAdapter/v1',class_name='PlannerAdapter')))
b=api('bootstrap');c=b['config'];draft=dict(earth_field=c['earth_field'],ore_bodies=c['ore_bodies'],geology=b['geology']['layers'],drone=c['drone'],planner=p['id'],terrain_asset=None)
run=api('start',dict(draft=draft,backend='kinematic',verification_steps=4,trust_source=p["sha256"]))
for _ in range(40):
    s=api('run/'+run['run_id'])
    if s['state'] in ('TIME_LIMIT','FAILED','COMPLETED'):
        report=dict(passed=s['state'] in ('TIME_LIMIT','COMPLETED') and s.get('step',0)>0,scope='External PlannerAdapter import/construction and trajectory execution; no algorithm-quality claim',plugin=p,run_id=run['run_id'],result=s);(ROOT/'external_adapter_verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps({'passed':report['passed'],'state':s['state'],'steps':s.get('step'),'error':s.get('error')},ensure_ascii=False));break
    time.sleep(1)
