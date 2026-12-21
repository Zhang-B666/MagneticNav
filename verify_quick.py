"""Offline regression against the r7 QA database. No personal workspace access."""
import copy, json, shutil, tempfile, threading, time, uuid
from pathlib import Path
from types import SimpleNamespace
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from quick_service import QuickService

root=Path(__file__).resolve().parent
fixture=root/'output/playwright/qa-1797322246000/missions.sqlite3'
data=Path(tempfile.mkdtemp(prefix='quick-qa-'))
shutil.copyfile(fixture,data/fixture.name)
app=SimpleNamespace(DATA=data,ROOT=root)
q=QuickService(app)
old=q.read(dict(id='fly_33c5d7fa57c345baa2437087d395e16a'))
assert len(q.catalog()['items'])==2
def uid():
    return uuid.uuid4().hex
def submit(config,parent=None):
    body=dict(config=config,owner=uid(),name='独立验证',parent=parent,request=uid(),rate=8)
    body['check']=q.preflight(body)['check']
    ans=q.start(body)
    assert q.start(body)==ans
    return dict(**ans,owner=body['owner'])
def cmd(a,action):
    body=dict(**a,action=action,request=uid())
    q.command(body)
    q.command(body)
def wait(a,predicate):
    until=time.monotonic()+50
    while time.monotonic()<until:
        r=q.read(dict(**a,after=132))
        assert not r['error'],r
        if predicate(r):
            return r
        time.sleep(.1)
    raise TimeoutError(r)
a=submit(old['config'])
wait(a,lambda r:r['last']>=2)
cmd(a,'pause')
now=q.read(a)['last']
time.sleep(.5)
assert q.read(a)['last']==now
b=dict(a,owner=uid())
assert not q.read(b)['control']
cmd(b,'claim')
try:
    cmd(a,'resume')
    raise AssertionError('stale owner')
except ValueError:
    pass
cmd(b,'resume')
c=submit(dict(old['config'],radio=False),a['id'])
assert q.read(c)['state']=='queued'
wait(a,lambda r:r['state']=='completed')
actual=q.read(a)
assert len(actual['frames'])==len(old['frames'])==133
for f,g in zip(actual['frames'],old['frames']):
    for k in ('field','score','peaks','planes','exchange'):
        assert f[k]==g[k],(f['t'],k)
f=actual['frames'][85]
assert [m['score']['count'] for m in f['maps'].values()]==[2,3,2]
assert len(f['inputs'][0])==111
assert round(f['maps']['0']['score']['mean'],2)==5.43
print('PASS: 133 frames, 3 scopes, idempotency, pause, claim, queue')
wait(c,lambda r:r['last']>=85)
cmd(c,'stop')
wait(c,lambda r:r['state']=='stopped')
f=q.read(c)['frames'][85]
assert len(f['inputs'][0])==86 and f['maps']['0']['score']['count']==1
invalid=copy.deepcopy(old['config'])
invalid['ores'][0]['depth']=1
try:
    submit(invalid)
    raise AssertionError('invalid ore accepted')
except ValueError as e:
    assert 'M1' in str(e)
assert fixture.read_bytes()==(data/fixture.name).read_bytes()
print('PASS: no radio, stop, geometry, legacy source unchanged',data)

