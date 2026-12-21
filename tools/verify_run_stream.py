"""Exercise gzip SSE and the actual browser patch decoder with synthetic frames.

Run from the workbench: python -B tools/verify_run_stream.py
Requires Node.js. No server or existing flight directory is needed.
"""
import gzip
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import run_stream as stream


def frame(step):
    # Include an occasional full trail resample, an overlapping motion window,
    # both observation layers, a changing old row and an unchanged dense map.
    trail = [[i * .05, 4, 7] for i in range(400 + step)]
    poses = [[i, *trail[i], 0, 0, 0, 1] for i in range(step, step+12)]
    if step == 8:
        trail = trail[::2]
    rows = [[i, 2, i % 96, i // 96, 7, i*.005, 48000+i*.005, 7, 7, 1] for i in range(300+step)]
    rows[5][1] = 2 + step
    values = [[i*.3 + j*.07 for i in range(32)] for j in range(32)]
    values[3][step] = None
    plane = dict(trajectory=trail, motion_poses=poses, position=trail[-1], samples=step)
    status = dict(state='RUNNING', step=step, time_s=step/40, message='模拟帧',
                  observation_map=dict(cells=rows, accepted=step),
                  leader_observation_map=dict(cells=rows[:128], accepted=step),
                  map=dict(values=values, source='observed_samples'),
                  comparison={'reference': 'omit'}, output_dir='omit',
                  aircraft=[dict(plane, id=i) for i in (1, 2)])
    if step == 4:
        status['state'] = 'PAUSED'
    if step == 12:
        status.pop('map')
        status['observation_map']['cells'] = []
    if step == 15:
        status.update(state='INTERRUPTED', error='模拟中断')
    return status


class Reader:
    def __init__(self, port, cursor=''):
        self.http = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
        self.http.request('GET', '/stream', headers={'Accept-Encoding': 'gzip', 'Last-Event-ID': cursor})
        self.response = self.http.getresponse()
        assert self.response.getheader('Content-Type').startswith('text/event-stream')
        assert self.response.getheader('Content-Encoding') == 'gzip'
        self.buffer = b''
        self.gz = zlib.decompressobj(31)
        self.size = 0

    def event(self):
        while True:
            while b'\n\n' not in self.buffer:
                chunk = self.response.read1(65536)
                assert chunk, 'stream closed before expected event'
                self.size += len(chunk)
                self.buffer += self.gz.decompress(chunk)
            packet, self.buffer = self.buffer.split(b'\n\n', 1)
            parts = dict(line.split(': ', 1) for line in packet.decode().splitlines())
            if 'id' in parts:
                parts['data'] = json.loads(parts['data'])
                return parts

    def close(self):
        self.response.close()
        self.http.close()


NODE = """
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {mergeFlight,watchRun} from './dist/mission/telemetry.js'
const {packets,expected}=JSON.parse(readFileSync(0,'utf8'))
let state,id
for (const [index,packet] of packets.entries()){
 if (packet.event==='snapshot') state=packet.data
 else {
   assert.equal(packet.data.base,id)
   const saved=JSON.stringify(state)
   const next=mergeFlight(state,packet.data.patch)
   assert.equal(JSON.stringify(state),saved,'interpolation history changed')
   state=next
 }
 id=packet.id
 assert.deepEqual(state,expected[index])
}
let source,notices=0,reads=0
globalThis.document=Object.assign(new EventTarget(),{hidden:false,body:{hasAttribute:()=>false}})
class MockSource extends EventTarget{
 constructor(){super();source=this}
 close(){this.closed=true}
}
globalThis.window=Object.assign(new EventTarget(),{EventSource:MockSource})
globalThis.EventSource=MockSource
globalThis.fetch=async()=>{reads++;return {ok:true,json:async()=>({state:'STOPPED'})}}
const seen=[]
watchRun('test',(s,t)=>seen.push([s.state,t]),()=>notices++,()=>assert.fail())
const send=(name,data)=>source.dispatchEvent(Object.assign(new Event(name),{lastEventId:'a',data:JSON.stringify(data)}))
send('snapshot',{state:'RUNNING'})
send('delta',{base:'missing',patch:{}})
await new Promise(resolve=>setTimeout(resolve,15))
assert.equal(source.closed,true)
assert.deepEqual(seen,[['RUNNING','实时'],['STOPPED','轮询']])
assert.equal(notices,1)
window.dispatchEvent(new Event('pageshow'))
assert.equal(reads,1)
watchRun('test',()=>{},()=>{},()=>assert.fail())
document.hidden=true
document.dispatchEvent(new Event('visibilitychange'))
assert.equal(source.closed,true)
const old=source
document.hidden=false
document.dispatchEvent(new Event('visibilitychange'))
assert.notEqual(source,old)
send('snapshot',{state:'INTERRUPTED'})
assert.equal(source.closed,true)
"""


def check(folder):
    status = folder / 'status.json'
    status.write_text(json.dumps(frame(0)), encoding='utf8')

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            stream.serve_run_stream(self, folder, lambda: json.loads(status.read_bytes()))

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    readers, packets, expected = [], [], []
    compressed_full = 0
    try:
        port = server.server_port
        primary = Reader(port)
        readers.append(primary)
        for i in range(16):
            current = frame(i)
            if i:
                temp = folder / 'status.next'
                temp.write_text(json.dumps(current), encoding='utf8')
                temp.replace(status)
            expected.append(stream.display_state(current))
            compressed_full += len(gzip.compress(json.dumps(expected[-1], ensure_ascii=False,
                                                   separators=(',', ':')).encode(), compresslevel=1))
            packet = primary.event()
            assert packet['event'] == ('delta' if i else 'snapshot')
            packets.append(packet)
            if i == 6:
                resumed = Reader(port, packets[3]['id'])
                readers.append(resumed)
                assert [resumed.event() for _ in range(3)] == packets[4:7]
                stale = Reader(port, 'expired')
                readers.append(stale)
                snapshot = stale.event()
                assert snapshot['event'] == 'snapshot' and snapshot['data'] == expected[-1]
                assert snapshot['id'] == packet['id']
        assert primary.gz.eof
        assert primary.size < compressed_full
        subprocess.run(['node', '--input-type=module', '--eval', NODE], cwd=ROOT, check=True,
                       input=json.dumps(dict(packets=packets, expected=expected)).encode())
        for _ in range(40):
            if folder not in stream._channels:
                break
            time.sleep(.05)
        assert folder not in stream._channels, 'terminal reader retained'
        print(json.dumps(dict(synthetic_frames=len(expected), streams=len(readers),
                              gzip_full_bytes=compressed_full, gzip_stream_bytes=primary.size,
                              replayed_deltas=3, stale_cursor='snapshot', invalid_chain='poll',
                              decoded_states_equal=True, terminal_released=True), indent=2))
    finally:
        for reader in readers:
            reader.close()
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
