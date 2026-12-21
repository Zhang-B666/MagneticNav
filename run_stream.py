"""Read-only SSE view of the worker's last published flight state.

Running readers share one bounded history per run. A slow/reconnecting reader
either gets an unbroken chain of patches or one self-contained snapshot.
The worker and archive remain the authorities for timestamps and measurements.
"""
from collections import deque
import json
import threading
import time
import uuid
import zlib


TERMINAL = {'COMPLETED', 'FAILED', 'TIME_LIMIT', 'STOPPED', 'INTERRUPTED'}
MAX_HISTORY = 4 * 1024 * 1024
RECONNECT_GRACE = 15


def display_state(source):
    # Never publish evaluation references, raw tracebacks, or local paths here.
    # Only the fields consumed by the live workbench are carried over SSE.
    keys = ('state', 'time_s', 'step', 'updated_at', 'position', 'orientation_xyzw',
            'trajectory', 'motion_poses', 'samples', 'flight', 'aircraft', 'message',
            'error', 'stop_requested', 'observation_map', 'leader_observation_map',
            'communication')
    state = {k: source[k] for k in keys if k in source}
    if source.get('map'):
        state['map'] = {k: source['map'][k] for k in ('source', 'sample_count', 'values')
                        if k in source['map']}
    # Fleet workers also carry the lead trajectory for legacy single-plane clients.
    if state.get('aircraft'):
        state.pop('trajectory', None)
    return state


def make_patch(before, after):
    """Copy-on-write operations on a status dictionary, never on raw samples."""
    patch = {}
    removed = [key for key in before if key not in after]
    if removed:
        patch['remove'] = removed
    for key, value in after.items():
        old = before.get(key)
        if key in before and old == value:
            continue
        if isinstance(old, dict) and isinstance(value, dict):
            patch.setdefault('edit', {})[key] = make_patch(old, value)
            continue
        if isinstance(old, list) and isinstance(value, list):
            if key == 'aircraft' and len(old) == len(value) and all(
                    a.get('id') == b.get('id') for a, b in zip(old, value)):
                patch['planes'] = [make_patch(a, b) for a, b in zip(old, value)]
                continue
            if key == 'trajectory':
                # Downsampling may replace the last point or even the entire
                # trail. Keep only the verified prefix, never extrapolate.
                keep = 0
                while keep < min(len(old), len(value)) and old[keep] == value[keep]:
                    keep += 1
                patch['trail'] = [keep, value[keep:]]
                continue
            if key == 'motion_poses' and old and value:
                # Windows share the previous batch, keyed by simulation time.
                start = next((i for i, row in enumerate(old) if row == value[0]), len(old))
                overlap = len(old) - start
                if overlap and old[start:] == value[:overlap]:
                    patch['poses'] = [start, value[overlap:]]
                    continue
            if key in ('cells', 'values'):
                # Grid accumulation can change old cells as well as add new
                # ones. Row indexes preserve insertion order even after reset.
                updates = [[i, row] for i, row in enumerate(value)
                           if i >= len(old) or old[i] != row]
                if len(updates) < len(value):
                    patch.setdefault('rows', {})[key] = [len(value), updates]
                    continue
        patch.setdefault('set', {})[key] = value
    return patch


def _event(kind, event_id, obj):
    payload = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    return f'id: {event_id}\nevent: {kind}\ndata: {payload}\n\n'.encode()


def _stamp(path):
    try:
        info = path.stat()
        return info.st_ino, info.st_mtime_ns, info.st_size
    except (FileNotFoundError, PermissionError):
        return None


class Channel:
    def __init__(self, folder):
        self.folder = folder
        self.lock = threading.Lock()
        self.state = self.event_id = self.stamp = None
        self.next_probe = self.next_refresh = 0
        self.history = deque()
        self.size = self.users = 0
        self.timer = None

    def _refresh(self, read):
        now = time.monotonic()
        if now < self.next_probe:
            return
        stamp = (_stamp(self.folder / 'status.json'), _stamp(self.folder / 'command.json'))
        if stamp != self.stamp or now >= self.next_refresh:
            # Also check process liveness when a paused or crashed worker
            # stops making files. The REST reader owns stop/exit handling.
            state = display_state(read())
            self.stamp, self.next_refresh = stamp, now + 2
            if self.state != state:
                next_id = uuid.uuid4().hex
                if self.state is not None:
                    packet = _event('delta', next_id, {'base': self.event_id,
                                                       'patch': make_patch(self.state, state)})
                    self.history.append((self.event_id, packet))
                    self.size += len(packet)
                    while self.size > MAX_HISTORY or len(self.history) > 48:
                        self.size -= len(self.history.popleft()[1])
                self.event_id, self.state = next_id, state
        self.next_probe = now + (.08 if self.state['state'] == 'RUNNING' else .18)

    def pending(self, read, cursor):
        with self.lock:
            self._refresh(read)
            terminal = self.state['state'] in TERMINAL
            if cursor == self.event_id and not terminal:
                return self.event_id, (), False
            packets = []
            for base, packet in self.history:
                if packets or base == cursor:
                    packets.append(packet)
            if not packets:
                packets.append(_event('snapshot', self.event_id, self.state))
            return self.event_id, packets, terminal


_channels = {}
_lock = threading.Lock()


def _acquire(folder):
    with _lock:
        channel = _channels.get(folder)
        if channel is None:
            channel = _channels[folder] = Channel(folder)
        if channel.timer:
            channel.timer.cancel()
            channel.timer = None
        channel.users += 1
        return channel


def _release(channel):
    def expire():
        with _lock:
            if not channel.users and _channels.get(channel.folder) is channel:
                _channels.pop(channel.folder)
    with _lock:
        channel.users -= 1
        if channel.users:
            return
        if not channel.state or channel.state['state'] in TERMINAL:
            _channels.pop(channel.folder)
        else:
            channel.timer = threading.Timer(RECONNECT_GRACE, expire)
            channel.timer.daemon = True
            channel.timer.start()


def serve_run_stream(handler, folder, read):
    """Serve one validated run path. Delegate initial errors to the HTTP handler."""
    if not folder.is_dir():
        raise FileNotFoundError
    channel = _acquire(folder)
    try:
        cursor = handler.headers.get('Last-Event-ID')
        cursor, packets, terminal = channel.pending(read, cursor)
        handler.close_connection = True
        handler.connection.settimeout(10)
        handler.send_response(200)
        handler.send_header('Content-Type', 'text/event-stream; charset=utf-8')
        handler.send_header('X-Accel-Buffering', 'no')
        handler.send_header('Connection', 'close')
        handler.send_header('Vary', 'Accept-Encoding')
        gzip = 'gzip' in handler.headers.get('Accept-Encoding', '').lower()
        compressor = zlib.compressobj(1, zlib.DEFLATED, 31) if gzip else None
        if gzip:
            handler.send_header('Content-Encoding', 'gzip')
        handler.end_headers()

        def send(content, final=False):
            if compressor:
                content = compressor.compress(content) + compressor.flush(
                    zlib.Z_FINISH if final else zlib.Z_SYNC_FLUSH)
            handler.wfile.write(content)
            handler.wfile.flush()

        try:
            send(b'retry: 900\n\n')
            last = time.monotonic()
            while True:
                if packets:
                    send(b''.join(packets), terminal)
                    if terminal:
                        return
                    last = time.monotonic()
                elif time.monotonic() - last >= 5:
                    send(b'event: ping\ndata: {}\n\n')
                    last = time.monotonic()
                time.sleep(.09)
                cursor, packets, terminal = channel.pending(read, cursor)
        except (ConnectionError, TimeoutError):
            return
        except Exception:
            # Headers are committed. Reconnect via the normal HTTP path so
            # errors cannot be mistaken for partial telemetry.
            try:
                send(b'event: resync\ndata: {}\n\n', True)
            except OSError:
                pass
    finally:
        _release(channel)
