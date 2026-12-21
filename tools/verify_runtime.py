"""Windows lifecycle regression. Use the delivery Python. No production port or data."""
import base64
from contextlib import closing
import ctypes as ct
from ctypes import wintypes as wt
from datetime import datetime
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError, URLError
import uuid

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / 'output/r21/runtime.json'
TERMINAL = {'FAILED', 'STOPPED', 'INTERRUPTED', 'COMPLETED', 'TIME_LIMIT'}
KERNEL = ct.WinDLL('kernel32', use_last_error=True)
LOCAL = build_opener(ProxyHandler({}))


def wait(check, timeout=75):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        time.sleep(.08)
    raise TimeoutError(check)


def children(pid):
    """Only return direct children of the test server, never act on their PIDs."""
    class Entry(ct.Structure):
        _fields_ = [('size', wt.DWORD), ('usage', wt.DWORD), ('pid', wt.DWORD),
                    ('heap', ct.c_size_t), ('module', wt.DWORD), ('threads', wt.DWORD),
                    ('parent', wt.DWORD), ('priority', wt.LONG), ('flags', wt.DWORD),
                    ('name', wt.WCHAR * 260)]
    KERNEL.CreateToolhelp32Snapshot.restype = wt.HANDLE
    h = wt.HANDLE(KERNEL.CreateToolhelp32Snapshot(2, 0))
    if h.value == wt.HANDLE(-1).value:
        raise ct.WinError(ct.get_last_error())
    try:
        items = {}
        row = Entry(size=ct.sizeof(Entry))
        if not KERNEL.Process32FirstW(h, ct.byref(row)):
            raise ct.WinError(ct.get_last_error())
        while True:
            if row.parent == pid:
                items[row.pid] = row.name.lower()
            if not KERNEL.Process32NextW(h, ct.byref(row)):
                return items
    finally:
        KERNEL.CloseHandle(h)


def counters(proc):
    class Memory(ct.Structure):
        _fields_ = [('size', wt.DWORD), ('faults', wt.DWORD)] + [
            (field, ct.c_size_t) for field in ('peak', 'working', 'p1', 'p2', 'n1', 'n2',
                                              'pagefile', 'peak_pagefile', 'private')]
    handle = wt.HANDLE(int(proc._handle))
    count, memory = wt.DWORD(), Memory(size=ct.sizeof(Memory))
    if not (KERNEL.GetProcessHandleCount(handle, ct.byref(count)) and
            KERNEL.K32GetProcessMemoryInfo(handle, ct.byref(memory), ct.sizeof(memory))):
        raise ct.WinError(ct.get_last_error())
    return dict(handles=count.value, private_bytes=memory.private, working_bytes=memory.working,
                children=len(children(proc.pid)))


class Service:
    def __init__(self, workspace):
        self.root = workspace
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            self.port = sock.getsockname()[1]
        assert self.port not in (8766, 18871)
        self.proc = None

    def api(self, path, data=None, expected=200, timeout=120):
        req = Request(f'http://127.0.0.1:{self.port}/api/{path}',
                      data=json.dumps(data).encode() if data is not None else None,
                      headers={'Content-Type': 'application/json'})
        try:
            response = LOCAL.open(req, timeout=timeout)
        except HTTPError as error:
            response = error
        with response:
            value = json.load(response)
            assert response.status == expected, (path, response.status, str(value)[:450])
            return value

    def start(self):
        log = self.root/'test-server.log'
        env = dict(os.environ, AEROMAG_WORKSPACE=str(self.root), OPENBLAS_NUM_THREADS='1',
                   MKL_NUM_THREADS='1', OMP_NUM_THREADS='2', NUMBA_NUM_THREADS='2')
        with log.open('ab') as stream:
            self.proc = subprocess.Popen([sys.executable, '-B', '-X', 'utf8', str(ROOT/'server.py'),
                                          str(self.port)], cwd=ROOT, env=env, stdout=stream,
                                         stderr=stream, creationflags=subprocess.CREATE_NO_WINDOW)
        def ready():
            if self.proc.poll() is not None:
                raise RuntimeError(log.read_text(encoding='utf8', errors='replace')[-800:])
            try:
                return self.api('bench', timeout=2)
            except (URLError, TimeoutError):
                return None
        boot = wait(ready)
        assert boot['workspace_id'] == hashlib.sha256(str(self.root.resolve()).lower().encode()).hexdigest()
        return boot['build']

    def abort(self):
        if self.proc is None:
            return
        pid = self.proc.pid
        if self.proc.poll() is None:
            self.proc.kill()  # The specific test server Popen handle only.
        self.proc.wait(timeout=10)
        wait(lambda: not children(pid), 15)

    def job(self, identifier):
        with closing(sqlite3.connect(self.root/'catalog.sqlite3')) as db:
            row = db.execute('SELECT state, pid, created FROM run_jobs WHERE id=?', (identifier,)).fetchone()
        assert row and row[1] and row[2]
        return row

    def status(self, identifier, goal):
        def check():
            data = self.api('run/' + identifier)
            if data['state'] == goal and (goal not in TERMINAL or self.job(identifier)[0] == goal):
                return data
            if data['state'] in TERMINAL and data['state'] != goal:
                raise AssertionError((goal, data['state'], data.get('error'), data.get('message')))
        return wait(check)


def prepare(server):
    buf = BytesIO()
    x = np.linspace(-60, 60, 41)
    xx, yy = np.meshgrid(x, x)
    np.savez(buf, x_m=x, y_m=x, elevation_m=np.sin(xx/20)*np.cos(yy/17),
             source_name='runtime-synthetic')
    terrain = server.api('upload', dict(name='ridge.npz', kind='terrain',
                                        data=base64.b64encode(buf.getvalue()).decode()))
    draft = dict(workbench=10, terrain_asset=terrain['id'], backend='kinematic',
                 planner='fixed_lawnmower', survey_lines=8, aircraft_count=1,
                 drone=dict(initial_position_enu_m=[0, 0, 22], terrain_tracking_clearance_m=20,
                            tracking_speed_mps=3), ore_bodies=[])
    key = server.api('forward', dict(draft=draft))['key']
    return dict(draft=draft, backend='kinematic', field_key=key)


def concurrent(server, body):
    api = server.api
    config = json.loads(subprocess.check_output([
        'node', '--input-type=module', '-e',
        "import {defaults} from './dist/mission/scenario.js'; import {readFileSync} from 'node:fs';"
        "console.log(JSON.stringify(defaults(JSON.parse(readFileSync('dist/mission/site.json')))))"],
        cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW))
    quick = dict(config=config, owner=uuid.uuid4().hex, request=uuid.uuid4().hex,
                 rate=1, name='R21 isolated overlap')
    quick['check'] = api('v2/preflight', quick)['check']
    qid = api('v2/runs', quick)['id']
    def quick_state():
        return api('v2/read', dict(id=qid, owner=quick['owner'], after=132))
    wait(lambda: quick_state()['last'] >= 1)
    a = api('start', body)['run_id']
    b = api('start', body)['run_id']
    # Capacity is about active flights. A worker which has acknowledged pause
    # no longer counts, so check the limit before requesting either pause.
    assert api('start', body, expected=409)['error_code'] == 'CONFLICT'
    api('command', dict(run_id=a, command='pause'))
    api('command', dict(run_id=b, command='pause'))
    before = quick_state()
    ore = dict(shape='ellipsoid', center_enu_m=[0, 0, -28], dimensions_m=[42, 42, 35], susceptibility_si=.1)
    other = api('forward', dict(draft=dict(body['draft'], ore_bodies=[ore])))
    assert other['key'] != body['field_key']
    server.status(a, 'PAUSED')
    server.status(b, 'PAUSED')
    nodes = children(server.proc.pid)
    assert 'node.exe' in nodes.values() and all(server.job(i)[1] in nodes for i in (a, b)), nodes
    wait(lambda: quick_state()['last'] > before['last'])
    after = quick_state()
    assert before['state'] == after['state'] == 'running'
    api('command', dict(run_id=b, command='stop'))
    server.status(b, 'STOPPED')
    c = api('start', body)['run_id']
    api('command', dict(run_id=c, command='stop'))
    server.status(c, 'STOPPED')
    api('command', dict(run_id=a, command='resume'))
    server.status(a, 'RUNNING')
    api('command', dict(run_id=a, command='pause'))
    paused = server.status(a, 'PAUSED')
    assert paused['step'] > 0
    old_pid = server.proc.pid
    server.abort()
    folder = server.root/'runs'/a
    snapshot = (folder/'status.json').read_bytes()
    assert json.loads(snapshot)['state'] == 'PAUSED'
    server.start()
    restored = server.status(a, 'INTERRUPTED')
    assert (folder/'status.before-interruption.json').read_bytes() == snapshot
    assert restored['previous_state'] == 'PAUSED' and restored['trajectory'] == paused['trajectory']
    for identifier in (b, c):
        server.status(identifier, 'STOPPED')
        assert not (server.root/'runs'/identifier/'status.before-interruption.json').exists()
    q = quick_state()
    assert q['state'] == 'interrupted' and q['last'] >= after['last']
    return dict(quick=qid, quick_frame_before=before['last'], quick_frame_after=after['last'],
                quick_recovered_last=q['last'], quick_recovered_state=q['state'],
                extra_forward_key=other['key'], workers_at_capacity=nodes, third_http=409,
                stopped=[b, c], reused_slot=True, interrupted=a, previous_state='PAUSED',
                preserved_step=paused['step'], preserved_samples=paused['samples'],
                preserved_sha256=hashlib.sha256(snapshot).hexdigest(), exact_snapshot=True,
                remaining_children_after_exit=len(children(old_pid)))


def run(server):
    report = dict(started_at=datetime.now().astimezone().isoformat(), port=server.port,
                  build=server.start(), fixture='120 m x 120 m synthetic terrain, 41 x 41 nodes')
    body = prepare(server)
    report['field_key'] = body['field_key']
    print('Prepared synthetic field', body['field_key'], flush=True)
    report['overlap'] = concurrent(server, body)
    print('Confirmed concurrency, stop, restart and exact snapshot', flush=True)
    report['before'] = counters(server.proc)
    # Windows may create conhost.exe for a hidden console. Record that baseline
    # separately; worker processes must still disappear between iterations.
    baseline = children(server.proc.pid)
    assert all(name == 'conhost.exe' for name in baseline.values()), baseline
    report['service_helpers'] = baseline
    report['rounds'] = []
    for i in range(10):
        identifier = server.api('start', dict(body, verification_steps=40))['run_id']
        result = server.status(identifier, 'TIME_LIMIT')
        folder = server.root/'runs'/identifier
        rows = (folder/'observations.jsonl').read_bytes().splitlines()
        assert result['step'] == 40 and result['samples'] == len(rows) > 0
        assert len((folder/'trajectory.csv').read_bytes().splitlines()) == 42
        assert json.loads((folder/'effective_config.json').read_bytes())['_forward']['key'] == body['field_key']
        assert server.api('forward', dict(run_id=identifier))['key'] == body['field_key']
        wait(lambda: children(server.proc.pid).items() <= baseline.items(), 10)
        time.sleep(.2)
        stats = counters(server.proc)
        stats['remaining_worker_children'] = len(children(server.proc.pid).items() - baseline.items())
        assert not stats['remaining_worker_children']
        report['rounds'].append(dict(run_id=identifier, state=result['state'], step=result['step'],
                                     saved_samples=len(rows), **stats))
        print('Round', i+1, result['state'], stats, flush=True)
    report['temporary_files'] = [str(path.relative_to(server.root)) for path in server.root.rglob('*')
                                 if path.suffix == '.tmp' or path.name.startswith(('.upload-', '.preview-'))]
    with closing(sqlite3.connect(server.root/'catalog.sqlite3')) as db:
        report['states'] = dict(db.execute('SELECT state, count(*) FROM run_jobs GROUP BY state'))
    assert not report['temporary_files']
    assert report['states'] == dict(TIME_LIMIT=10, STOPPED=2, INTERRUPTED=1)
    report['ended_at'] = datetime.now().astimezone().isoformat()
    return report


def planner_exit(server):
    """Exercise both the worker monitor and a hard service exit with nested planner jobs."""
    sys.path.insert(0, str(ROOT))
    from planner_process import scratch_prefix
    report = dict(build=server.start(), port=server.port)
    body = prepare(server)
    raw = (ROOT/'docs/多机观测共享示例.py').read_bytes()
    candidate = server.api('v2/library/source', dict(name='fleet.py', data=base64.b64encode(raw).decode()))
    plugin = server.api('v2/library/register', dict(code=candidate['code'], entry='plan', mode='online'))
    body.update(trust_source=plugin['sha256'], verification_steps=80)
    body['draft'].update(planner=plugin['id'], aircraft_count=2)
    root = Path(tempfile.gettempdir())
    for test, state in [('monitor', 'STOPPED'), ('restart', 'INTERRUPTED')]:
        identifier = server.api('start', body)['run_id']
        server.api('command', dict(run_id=identifier, command='pause'))
        server.status(identifier, 'PAUSED')
        pid = server.job(identifier)[1]
        assert list(children(pid).values()).count('python.exe') == 2
        prefix = scratch_prefix(server.root/'runs'/identifier)
        scratch = list(root.glob(prefix+'*'))
        assert len(scratch) == 2 and not any(any(p.iterdir()) for p in scratch), scratch
        # Synthetic residue checks scopes without touching unrelated temporary files.
        other = Path(tempfile.mkdtemp(prefix=scratch_prefix(server.root/'runs'/'other')))
        empty = Path(tempfile.mkdtemp(prefix=prefix))
        keep = Path(tempfile.mkdtemp(prefix=prefix))
        marker = keep/'retain.txt'
        marker.write_text('keep', encoding='ascii')
        try:
            if test == 'monitor':
                server.api('command', dict(run_id=identifier, command='stop'))
            else:
                server.abort()
                wait(lambda: not children(pid), 10)
                assert all(p.exists() for p in scratch)
                server.start()
            server.status(identifier, state)
            wait(lambda: not children(pid) and not any(p.exists() for p in [*scratch, empty]), 10)
            assert other.is_dir() and marker.read_text(encoding='ascii') == 'keep'
            report[test] = dict(id=identifier, state=state, planner_directories=len(scratch),
                                remaining_planners=len(children(pid)), remaining_empty_directories=0,
                                preserved_nonempty=True, preserved_other=True)
        finally:
            marker.unlink(missing_ok=True)
            for path in (other, keep, empty):
                if path.exists():
                    path.rmdir()
    return report


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='aeromag-runtime-') as temp:
        server = Service(Path(temp))
        try:
            if '--planner-exit' in sys.argv:
                report = planner_exit(server)
                REPORT = REPORT.with_name('planner_recovery.json')
            else:
                report = run(server)
        finally:
            server.abort()
    REPORT.parent.mkdir(exist_ok=True, parents=True)
    REPORT.write_text(json.dumps(report, indent=2), encoding='utf8')
    print('PASS', REPORT)
