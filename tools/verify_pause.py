"""Exercise active/resident capacities in an isolated loopback workspace."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
import time
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_runtime import LOCAL, ROOT, Service, prepare, wait
sys.path.insert(0, str(ROOT))
from runtime_guard import Conflict, Slots, read_json, write_json


def check_guards(root):
    """Only the matching worker acknowledgement may free a physical slot."""
    pool = Slots()
    run = pool.acquire('webots')
    def expect_full():
        try:
            pool.acquire('webots')
        except Conflict as exc:
            assert '运行名额已满' in str(exc)
        else:
            raise AssertionError('A missing or stale acknowledgement freed the physical slot')
    run.send(root, 'pause')
    expect_full()
    previous = read_json(root/'command.json')
    write_json(root/'status.json', dict(state='PAUSED', pause_sequence=previous['sequence']))
    survey = pool.acquire('webots')
    try:
        run.send(root, 'resume')
    except Conflict:
        assert read_json(root/'command.json') == previous
    else:
        raise AssertionError('A resident flight resumed into a running legacy survey')
    survey()
    with patch('runtime_guard.write_json', side_effect=PermissionError):
        try:
            run.send(root, 'resume')
        except PermissionError:
            pass
        else:
            raise AssertionError('Write failure not propagated')
    other = pool.acquire('webots')
    other()
    run.send(root, 'resume')
    run.send(root, 'pause')
    expect_full()
    run()
    run()
    assert not pool.residents
    print('PASS stale receipt, legacy survey exclusion, publication failure and idempotent release', flush=True)


def check(server, body, physical=False):
    api = server.api
    backend = 'webots' if physical else 'kinematic'
    draft = dict(body['draft'], backend=backend)
    if physical:
        raw = (ROOT/'docs/机型预设/四旋翼物理试飞示例.json').read_bytes()
        draft.update(vehicle_asset='asset_'+hashlib.sha256(raw).hexdigest()[:12],
                     control_version='velocity_v2', survey_lines=4)
    else:
        draft['drone'] = dict(draft['drone'], tracking_speed_mps=.5)
    key = api('forward', dict(draft=draft))['key']

    def start(count=1, expected=200, hover=False):
        request = dict(field_key=key, backend=backend, draft=dict(draft, aircraft_count=count),
                       hover_check=hover)
        if physical:
            request['verification_steps'] = 120
        result = api('start', request, expected=expected)
        if expected == 409:
            assert result['error_code'] == 'CONFLICT'
            return result['error']
        print('Started', backend, count, result['run_id'], flush=True)
        return result['run_id']

    def command(run, action, expected=200):
        return api('command', dict(run_id=run, command=action), expected=expected)

    def paused(run):
        state = server.status(run, 'PAUSED')
        command_file = server.root/'runs'/run/'command.json'
        assert state['pause_sequence'] == json.loads(command_file.read_bytes())['sequence']
        return state

    def stop(run):
        command(run, 'stop')
        server.status(run, 'STOPPED')
        command(run, 'stop')  # idempotent even after exit
        command(run, 'resume', 409)

    a = start()
    command(a, 'pause')
    command(a, 'pause')
    first = paused(a)
    assert first['step'] == 0
    b = start(2)
    if physical:
        assert '仍保持暂停' in command(a, 'resume', 409)['error']
    command(b, 'pause')
    second = paused(b)
    assert second['step'] == 0 and len(second['aircraft']) == 2
    assert paused(a) == first
    report = dict(paused=[a, b], paused_steps=[first['step'], second['step']])
    if physical:
        ports = []
        for run in (a, b):
            log = (server.root/'runs'/run/'process.log').read_bytes()
            ports.append(int(re.search(rb'Webots port (\d+)', log)[1]))
        assert len(set(ports)) == 2 and 29841 not in ports
        assert second['flight']['shared_world']
        report.update(world_ports=ports, active_limit=1, resident_limit=2)
    else:
        c = start()
        d = start()
        assert '仍保持暂停' in command(a, 'resume', 409)['error']
        assert '仍保持暂停' in command(b, 'resume', 409)['error']
        assert paused(a) == first and paused(b) == second
        command(d, 'pause')
        paused(d)
        report.update(active_limit=2, resident_limit=4)
    assert '请先结束' in start(expected=409)

    # Two resumes compete for one vacancy. Failed admission must not change
    # the losing command file or unfreeze either the clock or the observations.
    def compete(run):
        req = Request(f'http://127.0.0.1:{server.port}/api/command',
                      data=json.dumps(dict(run_id=run, command='resume')).encode(),
                      headers={'Content-Type': 'application/json'})
        try:
            response = LOCAL.open(req, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            result = json.load(response)
            if response.status == 200:
                assert result['accepted']
            else:
                assert response.status == 409 and '仍保持暂停' in result['error']
            return response.status

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(compete, (a, b)))
    assert sorted(outcomes) == [200, 409], outcomes
    winner, loser = (a, b) if outcomes[0] == 200 else (b, a)
    assert paused(loser) == (second if loser == b else first)
    report.update(concurrent_resumes=outcomes, continued=winner, stayed_paused=loser)
    if physical:
        for index, run in enumerate((winner, loser)):
            if index:
                command(run, 'resume')
            end = server.status(run, 'TIME_LIMIT')
            assert end['step'] == 120 and end['samples'] > 0
            report[run] = dict(steps=end['step'], samples=end['samples'], state=end['state'])
        hover = start(hover=True)
        assert '定点悬停' in command(hover, 'pause', 409)['error']
        stop(hover)
    else:
        command(winner, 'resume')
        server.status(winner, 'RUNNING')
        # Two closely spaced command cycles must never reuse an old acknowledgement.
        command(winner, 'pause')
        previous = paused(winner)
        command(winner, 'resume')
        command(winner, 'pause')
        wait(lambda: api('run/'+winner).get('pause_sequence') not in (None, previous['pause_sequence']))
        fresh = paused(winner)
        time.sleep(.6)
        assert paused(winner) == fresh
        command(loser, 'resume')
        server.status(loser, 'RUNNING')
        assert '仍保持暂停' in command(d, 'resume', 409)['error']
        stop(c)
        stop(d)
        stop(loser)
        server.abort()
        server.start()
        saved = server.status(winner, 'INTERRUPTED')
        assert saved['previous_state'] == 'PAUSED' and saved['step'] == fresh['step']
        command(winner, 'resume', 409)
        report.update(after_restart=saved['state'], preserved_step=saved['step'])
    print('PASS', backend, report, flush=True)
    return report


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='r21_pause_') as folder:
        service = Service(Path(folder))
        guard = service.root/'guard'
        guard.mkdir()
        check_guards(guard)
        try:
            report = dict(build=service.start(), workspace='isolated')
            body = prepare(service)
            if '--physical-only' not in sys.argv:
                report['kinematic'] = check(service, body)
            if '--webots' in sys.argv or '--physical-only' in sys.argv:
                report['webots'] = check(service, body, physical=True)
        except Exception:
            for logfile in service.root.glob('runs/*/process.log'):
                print(logfile.parent.name, logfile.read_text(encoding='utf8', errors='replace')[-1100:])
            raise
        finally:
            service.abort()
    dest = ROOT/'output/r21_pause'/('worlds.json' if '--physical-only' in sys.argv else 'flights.json')
    dest.parent.mkdir(exist_ok=True, parents=True)
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
