"""Read-only comparison with the active surveys captured before the R23 display work."""
import hashlib
import json
from pathlib import Path
from urllib.request import Request, urlopen

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'user_workspace'
EVIDENCE=ROOT/'output/r23'


def query(path,params=None):
    req=Request('http://127.0.0.1:8766/api/'+path,
                data=json.dumps(params).encode() if params else None,
                headers={'Content-Type':'application/json'})
    with urlopen(req,timeout=12) as response:
        return json.load(response)


def verify():
    baseline=json.loads((EVIDENCE/'baseline.json').read_bytes())
    live={s['id']:s for s in query('bench')['assets'] if s['kind']=='terrain' and not s.get('deleted_at')}
    scenes={}
    for path in (DATA/'world_cache').glob('*.scene.json'):
        scene=json.loads(path.read_bytes())
        scenes[scene['revision']]=path
    records={}
    for key,old in baseline.items():
        site=live[key]
        rev=site['ready']['revision']
        if site.get('sha256')!=old['sha'] or rev!=old['revision']:
            raise ValueError('Changed terrain '+key)
        scene=json.loads(scenes[rev].read_bytes())
        model=(8,old['box'],{k:v for k,v in scene.items() if k!='revision'})
        raw=json.dumps(model,sort_keys=True,allow_nan=False,separators=(',',':')).encode()
        if hashlib.sha256(raw).hexdigest()!=rev:
            raise ValueError('Changed scene '+key)
        files={}
        for k in ('terrain','mask','terrainGuardKey'):
            name=scene.get(k)
            if not name and k=='terrainGuardKey':continue
            if hashlib.sha256((DATA/'relief'/(name+'.bin')).read_bytes()).hexdigest()!=name:
                raise ValueError('Changed terrain layer '+key+' / '+k)
            files[k]=name
        view=None
        if site.get('manifest',{}).get('auto_photo'):
            view=query('terrain/scenery',dict(id=key,sha256=site.get('sha256')))
            if view['state']!='ready' or not all(k in view for k in ('image','canopy','context')):
                raise ValueError('Expected prepared view '+key)
        records[key]=dict(revision=rev,verified=files,display=view)
    runs=json.loads((EVIDENCE/'before-runs.json').read_text(encoding='utf-8-sig'))
    now={v['id']:v['state'] for v in query('v2/runs')['items']}
    unchanged=all(now.get(v['id'])==v['state'] for v in runs)
    return dict(sites=records,baseline_tasks=len(runs),task_states_match=unchanged)


if __name__=='__main__':
    data=verify()
    print(json.dumps(data,ensure_ascii=False,indent=2))
