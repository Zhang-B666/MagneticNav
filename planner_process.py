"""One short-lived process per external planner, with bounded, data-only replies.

This is a reliability boundary for trusted local Python, not an OS sandbox.
The application sends the first byte of source only after setting OS limits.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time


MAX_REQUEST = 32 * 1024 * 1024
MAX_REPLY = 2 * 1024 * 1024
MEMORY_POOL = 2 * 1024 ** 3
ONLINE_SECONDS = 2
ROUTE_SECONDS = 15


def scratch_prefix(folder):
    # The process can see the random working directory, never the run path.
    name = os.path.normcase(str(Path(folder).resolve()))
    return 'aeromag-planner-' + hashlib.sha256(name.encode('utf8')).hexdigest()[:24] + '-'


def reclaim_empty_scratch(folder):
    """After an abrupt worker exit reclaim only this run's empty directories.

    Leave anything containing files, links, or unexpected names for inspection.
    An unavailable temp volume must not block slot release or startup recovery.
    """
    try:
        prefix = scratch_prefix(folder)
        paths = Path(tempfile.gettempdir()).glob(prefix + '????????')
        for path in paths:
            if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
                continue
            for delay in (.01, .03, .06, .12, .24, 0):
                try:
                    path.rmdir()
                    break
                except PermissionError:
                    time.sleep(delay)
                except OSError:
                    break
    except OSError:
        pass


def _windows_job(pid, memory):
    """Keep the job handle in the caller. A worker exit also kills its planner."""
    from ctypes import wintypes as wt
    class Basic(ctypes.Structure):
        _fields_ = [
            ('process_time', ctypes.c_int64), ('job_time', ctypes.c_int64),
            ('flags', wt.DWORD), ('min_working', ctypes.c_size_t),
            ('max_working', ctypes.c_size_t), ('active', wt.DWORD),
            ('affinity', ctypes.c_size_t), ('priority', wt.DWORD), ('scheduling', wt.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [
            ('basic', Basic), ('io', ctypes.c_uint64 * 6),
            ('process_limit', ctypes.c_size_t), ('job_limit', ctypes.c_size_t),
            ('peak_process', ctypes.c_size_t), ('peak_job', ctypes.c_size_t)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)

    def api(name, result, *args):
        fn = getattr(kernel, name)
        fn.restype, fn.argtypes = result, args
        return fn

    create = api('CreateJobObjectW', wt.HANDLE, wt.LPVOID, wt.LPCWSTR)
    configure = api('SetInformationJobObject', wt.BOOL, wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD)
    open_process = api('OpenProcess', wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
    assign = api('AssignProcessToJobObject', wt.BOOL, wt.HANDLE, wt.HANDLE)
    close = api('CloseHandle', wt.BOOL, wt.HANDLE)
    job = create(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        limits = Extended()
        # KILL_ON_JOB_CLOSE | ACTIVE_PROCESS | PROCESS_MEMORY.
        limits.basic.flags = 0x2000 | 0x8 | 0x100
        limits.basic.active = 1
        limits.process_limit = memory
        if not configure(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        handle = open_process(0x0100 | 1, False, pid)  # SET_QUOTA | TERMINATE
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not assign(job, handle):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            close(handle)
    except BaseException:
        close(job)
        raise
    return lambda: close(job)


def _environment(folder):
    # Do not inherit project paths, proxy credentials, API tokens or Webots control settings.
    env = {k: os.environ[k] for k in ('SYSTEMROOT', 'WINDIR', 'COMSPEC', 'LANG')
           if k in os.environ}
    env.update(HOME=folder, USERPROFILE=folder, TEMP=folder, TMP=folder, TMPDIR=folder,
               MPLBACKEND='Agg', MPLCONFIGDIR=folder, OPENBLAS_NUM_THREADS='1',
               OMP_NUM_THREADS='1', MKL_NUM_THREADS='1', NUMBA_NUM_THREADS='1')
    return env


class PlannerProcess:
    def __init__(self, count, run_dir=None):
        prefix = scratch_prefix(run_dir) if run_dir else 'aeromag-planner-'
        self.temp = tempfile.TemporaryDirectory(prefix=prefix)
        self.proc = self.release_job = None
        self.memory = MEMORY_POOL // count
        windows = os.name == 'nt'
        try:
            self.proc = subprocess.Popen(
                [sys.executable, '-I', '-B', '-u', str(Path(__file__).with_name('planner_runner.py'))],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                cwd=self.temp.name, env=_environment(self.temp.name), start_new_session=not windows,
                creationflags=subprocess.CREATE_NO_WINDOW if windows else 0)
            if windows:
                self.release_job = _windows_job(self.proc.pid, self.memory)
        except BaseException:
            self.stop()
            raise

    def call(self, phase, args, timeout):
        """Time both pipe directions, including a plugin that stops reading."""
        if self.proc is None:
            raise RuntimeError('PLANNER_EXITED · 外部规划器已关闭')
        proc = self.proc
        try:
            frame = json.dumps([phase, args], allow_nan=False, ensure_ascii=False,
                               separators=(',', ':')).encode('utf-8') + b'\n'
            if len(frame) > MAX_REQUEST:
                raise ValueError('PLANNER_INPUT_LIMIT · 输入超出 32 MiB，请缩小地形或减少观测')
            lines = []

            def exchange():
                try:
                    proc.stdin.write(frame)
                    proc.stdin.flush()
                    lines.append(proc.stdout.readline(MAX_REPLY + 1))
                except (OSError, ValueError):
                    pass

            thread = threading.Thread(target=exchange, name='planner-io', daemon=True)
            thread.start()
            thread.join(timeout)
            if thread.is_alive():
                raise TimeoutError(f'PLANNER_TIMEOUT · {phase} 超过 {timeout} 秒，已终止外部规划器')
            if not lines or not lines[0]:
                raise RuntimeError('PLANNER_EXITED · 外部规划器意外退出，请检查依赖、内存或代码')
            if len(lines[0]) > MAX_REPLY or not lines[0].endswith(b'\n'):
                raise ValueError('PLANNER_OUTPUT_LIMIT · 外部规划器返回数据异常或超出 2 MiB')
            response = json.loads(lines[0])
            if not isinstance(response, dict):
                raise ValueError('PLANNER_PROTOCOL · 外部规划器返回了无效消息')
            if response.get('error'):
                raise ValueError(str(response['error'])[:320])
            return response
        except BaseException:
            self.stop()
            raise

    def stop(self):
        proc, self.proc = self.proc, None
        if proc is not None:
            if self.release_job:
                self.release_job()
                self.release_job = None
            elif os.name == 'posix':
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=3)
            proc.stdin.close()
            proc.stdout.close()
        # Windows may keep a process's cwd locked briefly after the exit signal.
        for wait in (.01, .02, .04, .08, .16, .32):
            try:
                self.temp.cleanup()
                return
            except PermissionError:
                time.sleep(wait)
        self.temp.cleanup()
