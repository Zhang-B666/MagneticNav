from urllib.request import urlopen,Request
from pathlib import Path
import json,time,sys
STEPS=int(sys.argv[1]) if len(sys.argv)>1 else 16
def api(path,data=None):
    req=Request('http://127.0.0.1:8766/api/'+path,data=None if data is None else json.dumps(data).encode(),headers={'Content-Type':'application/json'})
    with urlopen(req,timeout=90) as response:return json.load(response)
b=api('bootstrap');c=b['config'];d=dict(earth_field=c['earth_field'],ore_bodies=c['ore_bodies'],geology=b['geology']['layers'],drone=c['drone'],planner='sgp_aipp',terrain_asset=None)
r=api('start',dict(draft=d,backend='webots',verification_steps=STEPS));print('Run:',r['run_id'],flush=True)
for _ in range(120):
    s=api('run/'+r['run_id'])
    if s['state'] in ('FAILED','TIME_LIMIT','COMPLETED','STOPPED'):
        report=dict(run_id=r['run_id'],backend='Webots Mavic 2 Pro',planner='Original SGP-AIPP',mapping='Original RegionalSparseMap',bounded_new_test=True,result=s,passed=s['state'] in ('TIME_LIMIT','COMPLETED') and s.get('step',0)==STEPS)
        target='webots_verification.json' if STEPS==16 else 'webots_map_verification.json'
        (Path(__file__).resolve().parent/target).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps({'passed':report['passed'],'run_id':r['run_id'],'state':s['state'],'steps':s.get('step'),'samples':s.get('samples'),'map_metadata':(s.get('map') or {}).get('metadata'),'error':s.get('error')},ensure_ascii=False),flush=True);break
    time.sleep(2)
else:print('Run still preparing',r['run_id'])
