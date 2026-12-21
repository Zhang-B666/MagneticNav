"""Generate the read-only comparison from actual flights in a temporary workspace."""
import base64
import copy
import csv
from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_runtime import ROOT, Service
sys.path.insert(0,str(ROOT))
from runtime_guard import atomic_bytes, write_json


def pair(service):
    build=service.start()
    api=service.api
    draft=json.loads((ROOT/'qa_fixtures/r21_pair.json').read_bytes())
    source=ROOT/'docs/多机观测共享示例.py'
    item=api('v2/library/source',dict(name=source.name,data=base64.b64encode(source.read_bytes()).decode()))
    planner=api('v2/library/register',dict(name='多机观测共享',code=item['code'],entry='plan',mode='online'))
    draft.update(planner=planner['id'])
    key=api('forward',dict(draft=draft))['key']
    outcome=dict(build=build,generated=datetime.now().astimezone().isoformat(timespec='seconds'),
                 field_key=key,algorithm=planner['sha256'],world=draft['world_revision'],runs=[])
    output=BytesIO()
    configurations=[]
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('plan.py',source.read_bytes())
        for loss in (0,100):
            trial=copy.deepcopy(draft)
            trial['communication']['loss_pct']=loss
            assert api('forward/key',trial)['key']==key
            run=api('start',dict(draft=trial,backend='kinematic',trust_source=planner['sha256'],field_key=key))['run_id']
            status=service.status(run,'COMPLETED')
            folder=service.root/'runs'/run
            comm=status['communication']
            assert comm['out_of_range']==0 and comm['delivered']+comm['lost']+comm['pending']==comm['attempted']
            assert comm['delivered']>0 if loss==0 else comm['lost']==comm['attempted']
            configuration=json.loads((folder/'draft.json').read_bytes())
            assert configuration['communication'].pop('loss_pct')==loss
            configurations.append(configuration)
            samples={1:[],2:[]}
            for line in (folder/'observations.jsonl').read_text(encoding='utf8').splitlines():
                obs=json.loads(line)
                samples[obs['aircraft']].append(obs)
            assert [len(samples[i]) for i in (1,2)]==comm['local_samples']
            with (folder/'communication.csv').open(encoding='utf8', newline='') as f:
                events=list(csv.DictReader(f))
            assert len(events)==comm['attempted']==sum(comm['local_samples'])
            seen=set()
            for event in events:
                craft,index=int(event['source_uav']),int(event['local_index_1based'])
                assert index>0 and (craft,index) not in seen
                seen.add((craft,index))
                obs=samples[craft][index-1]
                assert obs['valid'] and abs(obs['timestamp_s']-float(event['sent_s']))<1e-8
                assert sum(int(event[k+'_mask']) for k in ('out_of_range','lost','delivered','pending'))==3-craft
            assert sum(int(e['delivered_mask'])==1 for e in events)+len(samples[1])==status['leader_observation_map']['accepted']
            tracks=[]
            for name in ('trajectory.csv','trajectory_02.csv'):
                with (folder/name).open(encoding='utf8') as f:
                    rows=list(csv.reader(f))
                assert len(rows)==status['step']+2
                tracks.append([list(map(float,row)) for row in rows[1:]])
            for name in ('trajectory.csv','trajectory_02.csv','communication.csv','observations.jsonl','draft.json','status.json'):
                archive.writestr(f'loss_{loss}/{name}',(folder/name).read_bytes())
            outcome['runs'].append(dict(id=run,steps=status['step'],seconds=status['time_s'],
                  tracks=tracks,communication=comm,all=status['observation_map']['accepted'],
                  leader=status['leader_observation_map']['accepted']))
        a,b=outcome['runs']
        assert configurations[0]==configurations[1]
        assert a['tracks'][1]==b['tracks'][1]
        assert a['steps']==b['steps'] and a['seconds']==b['seconds']
        delta=[i for i,(u,v) in enumerate(zip(a['tracks'][0],b['tracks'][0])) if u!=v]
        assert delta and delta[0]>0 and a['leader']>b['leader']
        outcome['first_difference']=delta[0]
        archive.writestr('comparison.json',json.dumps(outcome,ensure_ascii=False,indent=2))
    dest=ROOT/'dist/validation'
    atomic_bytes(dest/'r21-pair.zip',output.getvalue())
    write_json(dest/'r21-pair.json',outcome)
    for row in outcome['runs']:
        print(row['id'],row['steps'],row['seconds'],row['leader'],row['communication'],row['tracks'][0][-1])
    print('First differing step',delta[0])


if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='r21-example-') as temp:
        service=Service(Path(temp))
        try:
            pair(service)
        finally:
            service.abort()
