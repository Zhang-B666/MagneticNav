"""Regression for migrating paused/queued Quick jobs. Temporary local service only."""
from contextlib import closing
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import uuid
import zlib

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'tools')]
from verify_runtime import Service, children, wait


def uid():
    return uuid.uuid4().hex


def fixture():
    return json.loads(subprocess.check_output([
        'node','--input-type=module','-e',
        "import {defaults} from './dist/mission/scenario.js'; import {readFileSync} from 'node:fs';"
        "console.log(JSON.stringify(defaults(JSON.parse(readFileSync('dist/mission/site.json')))))"],
        cwd=ROOT,creationflags=subprocess.CREATE_NO_WINDOW))


def start(api,config,name):
    b=dict(config=config,name=name,owner=uid(),request=uid(),rate=8)
    b['check']=api('preflight',b)['check']
    return dict(id=api('runs',b)['id'],owner=b['owner'])


def seed(root):
    # The original scheduler must really be holding one job at frame 71,
    # with three older-schema waiters, when its private process exits.
    assert root.resolve().parent == Path(tempfile.gettempdir()).resolve()
    assert root.name.startswith('r21-quick-pause-') and not list(root.iterdir())
    path=ROOT/'output/r21_pause/before/quick_service.py'
    spec=importlib.util.spec_from_file_location('old_quick',path)
    old=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    q=old.QuickService(SimpleNamespace(DATA=root,ROOT=ROOT))
    config=fixture()
    a=start(q.endpoint,config,'legacy pause')
    wait(lambda:q.read(dict(a,after=132))['last']>=71)
    q.command(dict(a,action='pause',request=uid()))
    jobs=[a]+[start(q.endpoint,config,f'legacy queue {n}') for n in range(3)]
    assert [q.read(dict(j,after=132))['state'] for j in jobs]==['paused','queued','queued','queued']
    print(json.dumps(jobs),flush=True)


def blobs(dbpath,job):
    with closing(sqlite3.connect(dbpath)) as db:
        ref=db.execute('SELECT reference FROM flights WHERE id=?',(job['id'],)).fetchone()[0]
        frames=[r[0] for r in db.execute('SELECT data FROM snapshots WHERE flight=? ORDER BY t',(job['id'],))]
    return [ref,*frames]


def verify(root):
    a,b,c,d=json.loads(subprocess.check_output(
        [sys.executable,'-B','-X','utf8',str(Path(__file__).resolve()),'--seed',str(root)],
        cwd=ROOT,creationflags=subprocess.CREATE_NO_WINDOW,timeout=100))
    dbpath=root/'catalog.sqlite3'
    prior=blobs(dbpath,a)
    assert len(prior)>=73
    print('PASS legacy paused at',len(prior)-2,'plus three queued',flush=True)
    s=Service(root)
    def api(op,body,**kwargs):
        return s.api('v2/'+op,body,**kwargs)
    def state(j):
        return api('read',dict(j,after=132))
    def idle():
        # Windows can keep the server's console host alive between jobs.
        return 'node.exe' not in children(s.proc.pid).values()
    def until(j,status,frame=-1):
        def ready():
            r=state(j)
            if r['state']==status and r['last']>=frame:
                return r
            assert r['state'] not in ('failed','interrupted','completed','stopped'),r
        return wait(ready)
    def command(j,action):
        payload=dict(j,action=action,request=uid())
        api('commands',payload)
        api('commands',payload)
        return payload
    try:
        build=s.start()
        until(b,'running',1)
        assert state(a)['state']=='paused' and state(a)['control'] and blobs(dbpath,a)==prior
        assert [state(j)['queue_position'] for j in (c,d)]==[1,2]
        command(c,'stop')
        until(c,'stopped')
        assert not state(dict(a,owner=uid()))['control']
        api('commands',dict(a,action='resume',request=uid(),owner=uid()),expected=422)
        command(a,'resume')
        assert state(a)['queue_position']==2
        catalog={item['id']:item for item in api('catalog',{})['items']}
        assert [catalog[j['id']]['queue_position'] for j in (d,a)]==[1,2]
        start_at=time.monotonic()
        command(b,'pause')
        until(d,'running',1)
        elapsed=time.monotonic()-start_at
        assert state(b)['state']=='paused' and state(a)['queue_position']==1
        assert blobs(dbpath,a)==prior
        print('PASS legacy migration, ownership, queue rank and pause release',round(elapsed,3),flush=True)
        command(b,'stop')
        until(b,'stopped')
        command(d,'stop')
        until(d,'stopped')
        run=until(a,'running',len(prior)-1)
        assert run['control'] and blobs(dbpath,a)[:len(prior)]==prior
        pause=command(a,'pause')
        seen=state(a)['last']
        wait(idle,10)
        assert state(a)['last']==seen
        s.abort()
        s.start()
        assert state(a)['state']=='paused' and state(a)['last']==seen
        command(a,'resume')
        until(a,'running',seen+1)
        api('commands',pause)  # A retry of an earlier command must not kill the new child.
        until(a,'completed',132)
        actual=blobs(dbpath,a)
        assert len(actual)==134 and actual[:len(prior)]==prior
        print('PASS paused restart and duplicate command after resume',flush=True)
        config=fixture()
        clean=start(api,config,'uninterrupted')
        until(clean,'completed',132)
        assert actual==blobs(dbpath,clean)
        # Damage a *test-only* earlier frame. A resume must not append or rewrite.
        bad=start(api,config,'mismatch')
        until(bad,'running',2)
        command(bad,'pause')
        wait(idle,10)
        with closing(sqlite3.connect(dbpath)) as db, db:
            db.execute('UPDATE snapshots SET data=? WHERE flight=? AND t=1',
                       (zlib.compress(b'{"t":1}'),bad['id']))
        before=blobs(dbpath,bad)
        command(bad,'resume')
        mismatch=until(bad,'failed')
        assert '复核不一致' in mismatch['error'] and before==blobs(dbpath,bad)
        assert not list(root.rglob('*.tmp'))
        wait(idle,10)
        print(json.dumps(dict(build=build,legacy_last=len(prior)-2,legacy_waiters=3,release_to_frame1_s=round(elapsed,3),
            resumed_rank=2,paused_at_restart=seen,replayed_frames=133,reference_and_all_frames_identical=True,
            prefix_digest=sha256(b''.join(prior)).hexdigest(),cancelled_queued=True,stopped_active=True,
            cancelled_paused=True,owner_preserved=True,modified_snapshot_rejected=True,remaining_node_children=0)))
    finally:
        s.abort()


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--seed':
        seed(Path(sys.argv[2]))
    else:
        with tempfile.TemporaryDirectory(prefix='r21-quick-pause-') as folder:
            verify(Path(folder))
