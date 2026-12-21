"""Read-only, pre-encoded catalog snapshots and local API diagnostics."""
from __future__ import annotations
import gzip
import hashlib
import json
import logging
from logging.handlers import RotatingFileHandler
import re
import sqlite3
import threading
import traceback
import uuid
from zipfile import BadZipFile

from runtime_guard import Conflict

BUILD = '20261218-r23'
_ABSOLUTE = re.compile(r'(?i)(?:(?<![a-z])[a-z]:[\\/]|\\\\[^\\]|/(?:users|home|tmp|var|mnt|opt)/)')
_LOG = logging.getLogger('aeromag.http')


def configure_logs(root):
    if _LOG.handlers:
        return
    folder = root / 'logs'
    folder.mkdir(exist_ok=True)
    _LOG.addHandler(RotatingFileHandler(folder / 'server.jsonl', maxBytes=2_000_000,
                                        backupCount=2, encoding='utf8', delay=True))
    _LOG.propagate = False


def message(value, fallback='处理失败，请检查输入文件或查看本地日志'):
    lines = str(value).strip().splitlines()
    if not lines:
        return fallback
    text = lines[-1]
    if _ABSOLUTE.search(text) or 'Traceback (' in text:
        return fallback
    if len(lines) > 1 and ': ' in text:
        text = text.split(': ', 1)[1]
    return text[:480]


def public(obj):
    if isinstance(obj, dict):
        return {k: public(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [public(x) for x in obj]
    if isinstance(obj, str) and _ABSOLUTE.search(obj):
        return '本机资源'
    return obj


def error_info(exc, endpoint, status=None):
    if status is None:
        if isinstance(exc, FileNotFoundError):
            status = 404
        elif isinstance(exc, Conflict):
            status = 409
        elif isinstance(exc, sqlite3.OperationalError) and 'locked' in str(exc):
            status = 409
        elif isinstance(exc, (ValueError, KeyError, TypeError, SyntaxError, IndexError,
                              BadZipFile, OverflowError, UnicodeError, EOFError)):
            status = 422
        else:
            status = 500
    code, default = {
        400: ('BAD_REQUEST', '请求格式不正确，请检查 JSON'),
        403: ('FORBIDDEN', '请从本机工作台提交请求'),
        404: ('NOT_FOUND', '找不到指定的资源或记录'),
        409: ('CONFLICT', '任务或资源正在使用，请稍后重试'),
        413: ('TOO_LARGE', '上传数据超过大小限制'),
        422: ('INVALID_INPUT', '输入缺少必要字段或格式不正确'),
        429: ('RATE_LIMITED', '请求过多，请稍后重试'),
        500: ('INTERNAL_ERROR', '服务处理失败，请凭追踪号查看本地日志'),
    }[status]
    trace = uuid.uuid4().hex[:12]
    detail = default
    if isinstance(exc, (ValueError, Conflict)) and status in (404, 409, 422, 429):
        detail = message(exc, default)
        if detail.startswith('could not convert string to float'):
            detail = '请输入有效数字'
    if isinstance(exc, SyntaxError):
        detail = f'Python 第 {exc.lineno or 1} 行语法错误，请检查源码'
    if isinstance(exc, (BadZipFile, EOFError)):
        detail = '文件已损坏或内容不完整'
    if status >= 500:
        _LOG.error(json.dumps(dict(trace_id=trace, endpoint=endpoint, status=status,
                                   traceback=traceback.format_exc()), ensure_ascii=False))
    return dict(error=detail, error_code=code, trace_id=trace), status


class Catalog:
    def __init__(self, app):
        self.app = app
        self.workspace_id = hashlib.sha256(str(app.DATA.resolve()).lower().encode()).hexdigest()
        self.lock = threading.RLock()
        self.ready = {}
        self.refresh()

    def refresh(self):
        import resource_ready
        app = self.app
        with self.lock:
            records = app.library_assets()
            rows = resource_ready.catalog(app, records)
            payload = public(dict(build=BUILD, workspace_id=self.workspace_id, config=app.BASE,
                                  geology=app.GEO, control_period_s=app.control_periods(), assets=rows))
            blob = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
            tag = 'W/"' + hashlib.sha256(blob).hexdigest() + '"'
            self.ready = {a['id']: a.get('ready') for a in rows}
            self.records = records
            self.snapshot = (blob, gzip.compress(blob, compresslevel=1), tag)

    def send(self, handler):
        plain, packed, tag = self.snapshot
        unchanged = tag in handler.headers.get('If-None-Match', '').split(', ')
        handler.send_response(304 if unchanged else 200)
        handler.send_header('ETag', tag)
        handler.send_header('Vary', 'Accept-Encoding')
        handler.cache_policy = 'private, no-cache'
        if unchanged:
            handler.end_headers()
            return
        data = plain
        if 'gzip' in handler.headers.get('Accept-Encoding', '').lower():
            data = packed
            handler.send_header('Content-Encoding', 'gzip')
        handler.send_header('Content-Type', 'application/json; charset=utf-8')
        handler.send_header('Content-Length', str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)
