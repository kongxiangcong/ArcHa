from opc.tests.worker_fixture import custom
import json
from pathlib import Path
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient
from opc.core.workspace import TopicWorkspace
from opc.observer.api import create_app

PREFIX = '/api/observer/v1/topics/research'

def setup(root):
    w = TopicWorkspace(root, 'research')
    w.initialize('Check evidence', 1)
    config = {'expert': {'provider': 'custom', 'command': [sys.executable, '-c', 'import time; print("live",flush=True); time.sleep(30)'], 'timeout_seconds': 40}, 'executor': custom()}
    (root / '.archa/workers.json').write_text(json.dumps(config))
    return w

def test_two_pages_resume_once_and_stale_stop_preserves_new_execution(tmp_path):
    setup(tmp_path)
    with TestClient(create_app(tmp_path, control=True)) as client:
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda _: client.post(PREFIX + '/resume', json={}), range(2)))
        assert sorted(r.status_code for r in replies) == [202, 409]
        first = client.get(PREFIX).json()['execution']['id']
        assert client.post(PREFIX + '/stop', json={'execution_id': first}).json()['activity'] == 'idle'
        assert client.post(PREFIX + '/resume', json={}).status_code == 202
        second = client.get(PREFIX).json()['execution']['id']
        assert second != first
        assert client.post(PREFIX + '/stop', json={'execution_id': first}).json()['execution']['id'] == second
        assert client.post(PREFIX + '/stop', json={'execution_id': second}).json()['activity'] == 'idle'

def wait_idle(client):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        detail = client.get(PREFIX).json()
        if detail['activity'] == 'idle':
            return detail
        time.sleep(.02)
    raise AssertionError('execution did not finish')


def test_resume_budget_blocked_completed_and_failure(tmp_path):
    w = setup(tmp_path)
    config = {role: custom() for role in ('expert', 'executor')}
    (tmp_path / '.archa/workers.json').write_text(json.dumps(config))
    state = w.path / 'STATE.md'
    state.write_text(state.read_text().replace('IN_PROGRESS', 'BLOCKED'))
    with TestClient(create_app(tmp_path, control=True)) as client:
        assert client.post(PREFIX + '/resume', json={}).status_code == 202
        detail = wait_idle(client)
        assert (detail['status'], detail['completed_rounds']) == ('BUDGET_EXHAUSTED', 1)
        assert client.post(PREFIX + '/resume', json={}).status_code == 409
        assert client.post(PREFIX + '/resume', json={'add_rounds': 1}).status_code == 202
        detail = wait_idle(client)
        assert (detail['max_rounds'], detail['completed_rounds']) == (2, 2)
        state.write_text(state.read_text().replace('BUDGET_EXHAUSTED', 'COMPLETED'))
        assert client.post(PREFIX + '/resume', json={'add_rounds': 1}).status_code == 409
        assert client.get(PREFIX).json()['max_rounds'] == 2
        for invalid in (0, -1, True, '1'):
            assert client.post(PREFIX + '/resume', json={'add_rounds': invalid}).status_code == 422
        state.write_text(state.read_text().replace('COMPLETED', 'IN_PROGRESS'))
        config['expert'] = {'provider': 'custom', 'command': [sys.executable, '-c', 'import sys; print("failed evidence",flush=True); sys.exit(9)'], 'timeout_seconds': 10}
        (tmp_path / '.archa/workers.json').write_text(json.dumps(config))
        assert client.post(PREFIX + '/resume', json={}).status_code == 202
        detail = wait_idle(client)
        assert detail['error'] and detail['status'] == 'IN_PROGRESS'
        path = detail['rounds'][-1]['logs'][-1]['path']
        assert 'failed evidence' in client.get('/api/observer/v1/materials', params={'path': path}).json()['text']


def test_control_disabled_and_unknown_owner_are_explicit(tmp_path):
    w = setup(tmp_path)
    with TestClient(create_app(tmp_path)) as client:
        assert client.post(PREFIX + '/resume', json={}).status_code == 403
    record = {'id': 'abandoned', 'topic': 'research', 'controller': None, 'worker': 'starting', 'role': 'expert', 'round': 1, 'started_at': '2026-01-01T00:00:00Z'}
    (w.control / '.execution.json').write_text(json.dumps(record))
    with TestClient(create_app(tmp_path, control=True)) as client:
        assert client.get(PREFIX).json()['activity'] == 'unknown'
        assert client.post(PREFIX + '/resume', json={}).status_code == 409
        assert client.post(PREFIX + '/stop', json={'execution_id': 'abandoned'}).status_code == 409
        assert client.get(PREFIX).json()['activity'] == 'unknown'


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux flock holder visibility')
def test_observer_distinguishes_unattributed_locks_from_stale_execution(tmp_path):
    w = setup(tmp_path)
    TopicWorkspace(tmp_path, 'other').initialize('Other question', 1)
    import fcntl

    with TestClient(create_app(tmp_path, control=True)) as client:
        with (w.control / '.run.lock').open('r+') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            detail = client.get(PREFIX).json()
            assert detail['activity'] == 'unknown'
            assert detail['execution_lock_held'] and detail['active_topic'] is None
            assert detail['execution'] is None
            assert client.post(PREFIX + '/resume', json={}).status_code == 409

            with subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']) as process:
                try:
                    proc = Path(f'/proc/{process.pid}/stat').read_text().rsplit(')', 1)[1].split()
                    boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
                    controller = {'pid': process.pid, 'start': proc[19], 'boot': boot}
                    record = {'id': 'abandoned', 'topic': 'research', 'controller': controller,
                              'worker': None, 'role': 'expert', 'round': 1,
                              'started_at': '2026-01-01T00:00:00Z'}
                    (w.control / '.execution.json').write_text(json.dumps(record))
                    detail = client.get(PREFIX).json()
                    assert detail['activity'] == 'unknown'
                    assert detail['execution_lock_held'] and detail['active_topic'] is None
                finally:
                    process.terminate()

        overview = client.get('/api/observer/v1/topics').json()
        by_topic = {topic['topic']: topic for topic in overview['topics']}
        assert by_topic['research']['activity'] == by_topic['other']['activity'] == 'stale'
        assert not by_topic['research']['execution_lock_held']
        assert by_topic['research']['execution']['id'] == 'abandoned'
        assert by_topic['other']['execution'] is None
        stopped = client.post(PREFIX + '/stop', json={'execution_id': 'abandoned'}).json()
        assert stopped['activity'] == 'idle' and stopped['execution'] is None


def test_probe_breakpoint_http_continue_and_read_only_materials(tmp_path):
    w = setup(tmp_path)
    with w.writer():
        w.resume(1)
    (tmp_path / '.archa/workers.json').write_text(json.dumps({role: custom() for role in ('expert', 'executor')}))
    with TestClient(create_app(tmp_path, control=True)) as client:
        assert client.post(PREFIX + '/resume', json={'debug_probes': True}).status_code == 202
        detail = wait_idle(client)
        assert detail['probe_breakpoint'] and detail['completed_rounds'] == 0
        probe = detail['current_probe']
        assert probe['name'] == 'probe.md'
        assert client.get('/api/observer/v1/materials', params={'path': probe['path']}).json()['text']
        assert client.get(PREFIX).json()['completed_rounds'] == 0
        assert client.post(PREFIX + '/resume', json={}).status_code == 202
        detail = wait_idle(client)
        assert detail['probe_breakpoint'] and detail['completed_rounds'] == 1
        assert detail['current_round'] == 2 and detail['error'] is None
        assert client.post(PREFIX + '/resume', json={'debug_probes': False}).status_code == 202
        detail = wait_idle(client)
        assert detail['status'] == 'BUDGET_EXHAUSTED' and not detail['debug_probes']
        assert detail['current_probe'] is None
        assert client.post(PREFIX + '/resume', json={'debug_probes': 'true'}).status_code == 422


def test_http_revise_worker_and_failure_keep_current_probe(tmp_path):
    w = setup(tmp_path)
    config = {role: custom() for role in ('expert', 'executor')}
    config_path = tmp_path / '.archa/workers.json'
    config_path.write_text(json.dumps(config))
    with TestClient(create_app(tmp_path, control=True)) as client:
        assert client.post(PREFIX + '/resume', json={'debug_probes': True}).status_code == 202
        initial = wait_idle(client)
        worker = tmp_path / 'revise.py'
        worker.write_text("""import json, pathlib, sys
state, probe, topic = map(pathlib.Path, sys.argv[1:])
text = sys.stdin.read()
assert '<current_probe>' in text and 'Check evidence' in text
assert '<user_direction>' in text and 'Measure baseline' in text
state.write_text('Retain the baseline observations.')
state.with_name('decision.json').write_text(json.dumps({'status': 'IN_PROGRESS'}))
probe.write_text('Revised measurement design')
print('Revision diagnostic', flush=True)
""")
        config['expert'] = {'provider': 'custom', 'command': [sys.executable, str(worker), '{state_file}', '{output_file}', '{topic_dir}'], 'timeout_seconds': 5}
        config_path.write_text(json.dumps(config))
        assert client.post(PREFIX + '/revise', json={'feedback': 'Measure baseline'}).status_code == 202
        detail = wait_idle(client)
        assert detail['probe_breakpoint'] and detail['completed_rounds'] == 0
        assert detail['max_rounds'] == initial['max_rounds'] and detail['current_round'] == 1
        material = lambda path: client.get('/api/observer/v1/materials', params={'path': path}).json()['text']
        assert material(detail['current_probe']['path']) == 'Revised measurement design'
        assert not detail['rounds'][0]['completed']
        assert any('Revision diagnostic' in material(log['path']) for log in detail['rounds'][0]['logs'])
        worker.write_text("import pathlib,sys; pathlib.Path(sys.argv[2]).write_text('partial'); sys.exit(8)")
        assert client.post(PREFIX + '/revise', json={'feedback': 'Try another design'}).status_code == 202
        detail = wait_idle(client)
        assert 'code 8' in detail['error']
        assert material(detail['current_probe']['path']) == 'Revised measurement design'
        assert detail['completed_rounds'] == 0
        assert client.post(PREFIX + '/revise', json={'feedback': ' '}).status_code == 409
