"""Atomic snapshots, capacity limits and lifetime management for local flights."""
from __future__ import annotations

import contextlib
import ctypes
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import threading
import time
import uuid

from planner_process import reclaim_empty_scratch


class Conflict(ValueError):
    pass


# Bound lock storage even for thousands of archived runs. A process-local
# stripe serializes writers. Cross-process readers can still meet a Windows
# sharing violation during os.replace, so both sides retry that case.
_stripes = [threading.Lock() for _ in range(64)]


def read_json(path):
    for attempt in range(10):
        try:
            return json.loads(path.read_bytes())
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(.004 * (attempt + 1))


def atomic_bytes(path, data):
    path = Path(path)
    with _stripes[hash(path) % len(_stripes)]:
        _replace(path, data)


def _replace(path, data):
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp')
    try:
        with tmp.open('xb') as writer:
            writer.write(data)
        for attempt in range(10):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(.006 * (attempt + 1))
    finally:
        tmp.unlink(missing_ok=True)


def write_json(path, value):
    atomic_bytes(path, json.dumps(value, ensure_ascii=False, allow_nan=False).encode())


def webots_port(exclude=()):
    """Choose a free TCP port distinct from every resident world and the legacy survey."""
    for _ in range(12):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
            if port != 29841 and port not in exclude:
                return port
    raise Conflict('找不到空闲的 Webots 端口，请稍后重试')


class _Lease:
    """A resident process keeps its memory and port until its process tree exits."""
    def __init__(self, pool, backend, pausable, port):
        self.pool, self.backend, self.pausable, self.port = pool, backend, pausable, port
        self.pending = None
        self.parked = False

    def __call__(self):
        with self.pool.lock:
            self.pool.residents.discard(self)

    def active(self):
        # Resolve pending pauses at admission time, even if the client disconnected.
        # A stale PAUSED snapshot from a previous pause/resume cycle cannot free a slot.
        if self.pending:
            folder, sequence = self.pending
            try:
                status = read_json(folder / 'status.json')
            except (OSError, ValueError):
                return True
            if (isinstance(status, dict) and status.get('state') == 'PAUSED'
                    and status.get('pause_sequence') == sequence):
                self.pending = None
                self.parked = True
        return not self.parked

    def send(self, folder, command):
        # One admission lock covers new starts, resumes and command publication.
        # If writing the command fails, the previous reservation remains intact.
        with self.pool.lock:
            if command != 'stop' and not self.pausable:
                raise Conflict('定点悬停试飞不支持暂停或继续，可停止试飞')
            if command == 'resume' and not self.active():
                self.pool.check_active(self.backend, resuming=True)
            sequence = time.time_ns()
            write_json(folder / 'command.json', dict(command=command, sequence=sequence))
            if command == 'pause':
                self.pending = folder, sequence
            elif command == 'resume':
                self.pending = None
                self.parked = False


class Slots:
    """Quick runs schedule separately. One slot per flight, including a whole fleet."""
    # Pausing retains engine snapshots, map grids, and up to 2 GiB of planner
    # processes per experiment. Limit total residency at launch, never at pause.
    limits = {'kinematic': (2, 4, '运动学'), 'webots': (1, 2, 'Webots 物理仿真')}

    def __init__(self):
        self.lock = threading.Lock()
        self.residents = set()

    def check_active(self, backend, resuming=False):
        active, _, name = self.limits[backend]
        if sum(r.active() for r in self.residents if r.backend == backend) >= active:
            held = '本次实验仍保持暂停。' if resuming else ''
            raise Conflict(f'{name}运行名额已满（最多 {active} 个）。{held}请等待其他同类实验暂停或结束后重试')

    def acquire(self, backend, *, pausable=True):
        if backend not in self.limits:
            raise ValueError('不支持的飞行后端')
        with self.lock:
            _, resident, name = self.limits[backend]
            if sum(r.backend == backend for r in self.residents) >= resident:
                raise Conflict(f'{name}已保留 {resident} 个实验进程（含暂停的任务）。请先结束其中一个再新建')
            self.check_active(backend)
            port = webots_port({r.port for r in self.residents}) if backend == 'webots' else None
            lease = _Lease(self, backend, pausable, port)
            self.residents.add(lease)
            return lease


if os.name == 'nt':
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)

    def kernel_fn(name, *args, result=w.BOOL):
        fn = getattr(kernel, name)
        fn.argtypes, fn.restype = args, result
        return fn

    _create = kernel_fn('CreateJobObjectW', w.LPVOID, w.LPCWSTR, result=w.HANDLE)
    _set = kernel_fn('SetInformationJobObject', w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD)
    _attach = kernel_fn('AssignProcessToJobObject', w.HANDLE, w.HANDLE)
    _close = kernel_fn('CloseHandle', w.HANDLE)
    _times = kernel_fn('GetProcessTimes', w.HANDLE, *([ctypes.POINTER(ctypes.c_ulonglong)] * 4))

    class _Basic(ctypes.Structure):
        _fields_ = [('user', ctypes.c_longlong), ('job', ctypes.c_longlong),
                    ('flags', w.DWORD), ('min', ctypes.c_size_t), ('max', ctypes.c_size_t),
                    ('limit', w.DWORD), ('affinity', ctypes.c_size_t), ('priority', w.DWORD),
                    ('scheduling', w.DWORD)]

    class _Limits(ctypes.Structure):
        _fields_ = [('basic', _Basic), ('io', ctypes.c_ulonglong * 6),
                    ('memory', ctypes.c_size_t * 4)]


def attach_tree(proc):
    """No child may start a simulator until the parent has attached this handle."""
    if os.name != 'nt':
        return None, time.time_ns()
    handle = _create(None, None)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        limits = _Limits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        times = [ctypes.c_ulonglong() for _ in range(4)]
        if not (_set(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits))
                and _attach(handle, int(proc._handle))
                and _times(int(proc._handle), *(ctypes.byref(x) for x in times))):
            raise ctypes.WinError(ctypes.get_last_error())
        return handle, times[0].value
    except BaseException:
        _close(handle)
        raise


def close_tree(handle):
    if handle is not None:
        _close(handle)


def _legacy_commands():
    """Only old, untracked runs need a process inventory. Never signal a stored PID."""
    if os.name != 'nt':
        return None
    script = ("[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false); "
              "$ErrorActionPreference='Stop'; Get-CimInstance Win32_Process "
              "-Filter \"Name='python.exe' OR Name='webots.exe' OR Name='webots-bin.exe'\" "
              "| ForEach-Object { $_.CommandLine }")
    try:
        return subprocess.check_output(['powershell.exe', '-NoProfile', '-NonInteractive',
                                        '-Command', script], creationflags=subprocess.CREATE_NO_WINDOW,
                                       timeout=12, encoding='utf8').casefold()
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return None


class Jobs:
    def __init__(self, app):
        self.app = app
        self.leases = {}
        self.path = app.QUICK.path
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS run_jobs(
                id TEXT PRIMARY KEY, backend TEXT, pid INTEGER, created INTEGER,
                state TEXT, updated REAL)''')
        self.recover()

    def save(self, identifier, state, backend=None, pid=None, created=None):
        with contextlib.closing(sqlite3.connect(self.path, timeout=8)) as db, db:
            db.execute('''INSERT INTO run_jobs VALUES(?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET state=excluded.state,updated=excluded.updated''',
                       (identifier, backend, pid, created, state, time.time()))

    def recover(self):
        # QuickService holds the workspace lock. A second server cannot interrupt this one.
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            tracked = {r[0] for r in db.execute("SELECT id FROM run_jobs WHERE state='ACTIVE'")}
        commands = False
        for kind, pattern in [('runs', r'run_[a-f0-9]{12}'), ('surveys', r'exp_[a-f0-9]{12}')]:
            for path in (self.app.DATA / kind).glob('*/status.json'):
                folder = path.parent
                if not re.fullmatch(pattern, folder.name):
                    continue
                if folder.name in tracked:
                    reclaim_empty_scratch(folder)
                try:
                    raw = path.read_bytes()
                    data = json.loads(raw)
                    state = data['state']
                except (OSError, ValueError, KeyError, TypeError):
                    continue
                if not isinstance(state, str):continue
                if state.upper() in self.app.TERMINAL_RUN_STATES | {'COMPLETE'}:
                    if folder.name in tracked:
                        self.save(folder.name, state)
                    continue
                if folder.name not in tracked:
                    if commands is False:
                        commands = _legacy_commands()
                    if commands is None or folder.name in commands:
                        continue
                if path.read_bytes() != raw:
                    continue
                old = folder / 'status.before-interruption.json'
                if not old.exists():
                    atomic_bytes(old, raw)
                msg = '服务中断，已保留最后一次保存的数据。请复制实验重新运行。'
                data.update(state='INTERRUPTED' if kind == 'runs' else 'interrupted',
                            previous_state=state, message=msg, label=msg, interrupted_at=time.time())
                previous = path.stat()
                write_json(path, data)
                # The experiment list uses this timestamp as the last recorded flight time.
                os.utime(path, ns=(previous.st_atime_ns, previous.st_mtime_ns))
                self.save(folder.name, 'INTERRUPTED')

    def command(self, identifier, command):
        app = self.app
        folder = app.DATA / 'runs' / identifier
        with app.LOCK:
            state = app.read_status(folder)['state']
            if state in app.TERMINAL_RUN_STATES:
                if command == 'stop':
                    return dict(accepted=True, state=state)
                raise Conflict('任务已结束')
            previous = app.read_run_command(folder).get('command')
            if previous == 'stop' or state == 'STOPPING':
                if command == 'stop':
                    return dict(accepted=True, state='STOPPING')
                raise Conflict('任务正在停止')
            process = app.PROCESSES.get(identifier)
            lease = self.leases.get(identifier)
            if not lease or not process or process.poll() is not None:
                raise Conflict('此任务没有可控制的运行进程，请刷新实验记录')
            if previous != command:
                lease.send(folder, command)
            if command == 'stop':
                if state in ('QUEUED', 'BUILDING_WORLD', 'PREPARING'):
                    # Only the monitor owns this process tree. Never use a stored PID.
                    process.terminate()
                state = 'STOPPING'
            return dict(accepted=True, state=state)

    def launch(self, folder, backend, command, release):
        app = self.app
        identifier = folder.name
        env = dict(os.environ, AEROMAG_WEBOTS_PORT=str(release.port)) if release.port else None
        with (folder / 'process.log').open('w', encoding='utf8') as log:
            proc = subprocess.Popen([*command, '--managed'], cwd=app.ROOT, stdin=subprocess.PIPE,
                                    stdout=log, stderr=log, env=env,
                                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        handle = None
        try:
            handle, stamp = attach_tree(proc)
            self.save(identifier, 'ACTIVE', backend, proc.pid, stamp)
            with app.LOCK:
                app.PROCESSES[identifier] = proc
                self.leases[identifier] = release
                proc.stdin.write(b'1')
                proc.stdin.close()
                threading.Thread(target=self.monitor, args=(folder, proc, handle, release),
                                 name=identifier, daemon=True).start()
        except BaseException:
            with app.LOCK:
                app.PROCESSES.pop(identifier, None)
                self.leases.pop(identifier, None)
            close_tree(handle)
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            raise

    def monitor(self, folder, proc, handle, release):
        app = self.app
        try:
            proc.wait()
            with app.LOCK:
                current = app.read_status(folder)
                if current.get('state') not in app.TERMINAL_RUN_STATES:
                    stopped = app.read_run_command(folder).get('command') == 'stop'
                    current.update(state='STOPPED' if stopped else 'FAILED',
                                   message='任务已停止' if stopped else '执行进程意外退出，请查看任务日志')
                    write_json(folder / 'status.json', current)
                state = current['state']
        finally:
            close_tree(handle)
            reclaim_empty_scratch(folder)
            with app.LOCK:
                app.PROCESSES.pop(folder.name, None)
                self.leases.pop(folder.name, None)
            release()
        # A terminal job record also confirms its process tree and slot are gone.
        self.save(folder.name, state)
