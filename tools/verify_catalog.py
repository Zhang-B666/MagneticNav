"""Run with the delivery Python. Everything mutable is inside a disposable workspace."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace
from pathlib import Path
from urllib.request import Request
from urllib.error import HTTPError
import base64
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_runtime import Service, LOCAL, ROOT

sys.path.insert(0,str(ROOT))
from runtime_guard import write_json, read_json
import workbench_library as library


def b64(raw):
    return base64.b64encode(raw).decode('ascii')


def run(service):
    root=service.root
    report=dict(build=service.start())
    def catalog(etag=None):
        req=Request(f'http://127.0.0.1:{service.port}/api/bench',
                    headers={'If-None-Match':etag} if etag else {})
        try:
            with LOCAL.open(req,timeout=5) as r:
                return r.headers['ETag'], json.load(r)
        except HTTPError as exc:
            assert exc.code==304
            with exc:
                assert exc.read()==b''
            return etag,None
    tag,boot=catalog()
    assert service.api('v3/bootstrap')==boot and catalog(tag)[1] is None
    assert str(root).casefold() not in str(boot).casefold()
    assert service.api('v3/assets/asset_fa7000000008/preview')['z']
    with closing(sqlite3.connect(root/'catalog.sqlite3')) as db:
        db.execute('BEGIN IMMEDIATE')
        try:
            assert catalog()==(tag,boot)
        finally:
            db.rollback()
    report['read_with_db_writer']=True
    api=service.api
    for path in ['scene/scene_000000000000','run/run_000000000000','v3/runs/run_000000000000/stream','unknown']:
        obj=api(path,expected=404)
        assert obj['trace_id'] and obj['error_code']=='NOT_FOUND' and ':\\' not in str(obj)
    before=set((root/'assets').iterdir())
    for suffix,kind,raw in [('py','adapter_code',b'!'),('json','vehicle',b'[]'),
                            ('glb','vehicle',b'glTF'),('npz','terrain',b'bad archive')]:
        error=api('upload',dict(name='test.'+suffix,kind=kind,data=b64(raw)),422)
        assert error['trace_id'] and error['error_code']=='INVALID_INPUT'
        assert set((root/'assets').iterdir())==before and not list(root.glob('.upload-*'))
    report['rejected_without_changes']=['py','json','glb','npz']
    vehicle=api('upload',dict(name='test.json',kind='vehicle',
                       data=b64(b'{"dimensions_m":[1,1,1],"rotor_span_m":1.2}')))
    identifier=vehicle['id']
    newer,after=catalog(tag)
    assert newer!=tag and identifier in {a['id'] for a in after['assets']}
    for action in ['delete','restore']:
        api('v2/recycle',dict(action=action,scope='resource',ids=[identifier]))
        newer,after=catalog(newer)
        assert bool(next(a for a in after['assets'] if a['id']==identifier).get('deleted_at'))==(action=='delete')
    report['etag']=['304','import','delete','restore']
    source=api('v2/library/source',dict(name='fixture.py',data=b64(b'def plan(req): return [[1,1]]')))
    api('v2/library/register',dict(code=source['code'],entry='plan',output_frame='XXX'),422)
    assert not list((root/'plugins').iterdir())
    report['invalid_registration_rolled_back']=True
    api('field-preview',dict(draft=dict(ore_bodies=[None])),422)
    preview=api('field-preview',dict(draft=dict(ore_bodies=boot['config']['ore_bodies'])),timeout=160)
    assert preview['values'] and len(preview['y'])==len(preview['values'])
    assert not list((root/'runs').iterdir()) and not list(root.glob('.preview-*'))
    report['preview_shape']=[len(preview['y']),len(preview['x'])]
    sample=root/'snapshot.json'
    def writer(i):
        write_json(sample,dict(sequence=i,points=[i]*50))
        row=read_json(sample)
        assert row['points']==[row['sequence']]*50
    with ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(writer,range(200)))
    assert not list(root.glob('*.tmp'))
    report['atomic_writes']=200
    app=SimpleNamespace(QUICK=SimpleNamespace(path=root/'catalog.sqlite3'))
    with patch.object(library,'search',return_value=[dict(name='fixture')]):
        assert library.query_repositories(app,'fixture')['source']=='github'
    service.abort()
    service.start()
    assert api('v2/library/search',dict(query='fixture'))['source']=='cache'
    with closing(sqlite3.connect(app.QUICK.path)) as db, db:
        db.execute('UPDATE repository_cache SET fetched=?',(time.time()-90000,))
    with patch.object(library,'search',side_effect=ValueError('offline')):
        assert library.query_repositories(app,'fixture')['source']=='stale'
        assert library.query_repositories(app,'no results')['source']=='offline'
    report['search_fixture']=['persisted across restart','stale marked','offline marked']
    return report


if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='catalog-r21-') as name:
        service=Service(Path(name))
        try:
            result=run(service)
        except Exception:
            print((Path(name)/'test-server.log').read_text(encoding='utf8',errors='replace')[-1200:])
            raise
        finally:
            service.abort()
    out=ROOT/'output'/'r21'/'catalog.json'
    out.parent.mkdir(exist_ok=True,parents=True)
    write_json(out,result)
    print('PASS',result)
