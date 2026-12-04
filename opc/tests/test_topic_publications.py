"""Formal publication wait through the deployed CLI and Observer HTTP."""
from concurrent.futures import ThreadPoolExecutor
import json
import subprocess
import sys
import time

import pytest

from opc.tests.test_topic_cli import cli, project, scripted
from opc.tests.test_topic_recovery import crash_step
from opc.tests.worker_fixture import custom


def test_deployed_status_wait_times_out_without_change(project):
    cli(project, 'init', '--goal', 'Observe evidence')
    scripted(project)
    cli(project, 'step')

    started = time.monotonic()
    waiting = cli(project, 'status', '--after-seq', '0', '--timeout', '.25')

    assert time.monotonic() - started >= .25
    assert waiting['status'] == 'IN_PROGRESS'
    assert waiting['latest_seq'] == 0
    assert waiting['notifications'] == []
    assert waiting['timed_out'] is True


def test_wait_does_not_repeatedly_read_unchanged_round_documents(project):
    cli(project, 'init', '--goal', 'Observe evidence')
    scripted(project)
    for _ in range(3):
        cli(project, 'step')
    code = '''
import collections, json, pathlib, sys
sys.path.insert(0, sys.argv[1])
from opc.cli import main
read = pathlib.Path.read_text
reads = collections.Counter()
def track(path, *args, **kwargs):
    if path.name in ('probe.md', 'result.md'):
        reads[f'{path.parent.name}/{path.name}'] += 1
    return read(path, *args, **kwargs)
pathlib.Path.read_text = track
result = main(['status', '-p', sys.argv[2], '--topic', 'research', '--after-seq', '2', '--timeout', '.55'])
print(json.dumps(reads), file=sys.stderr)
raise SystemExit(result)
'''
    waiting = subprocess.run([sys.executable, '-c', code, str(project / '.archa/runtime'), str(project)],
                             capture_output=True, text=True)
    assert waiting.returncode == 0, waiting.stderr
    assert json.loads(waiting.stdout)['timed_out']
    assert json.loads(waiting.stderr) == {'step-01/probe.md': 1, 'step-01/result.md': 1, 'step-02/probe.md': 1}

    old_probe = project / '.archa/topics/research/steps/step-01/probe.md'
    old_probe.write_text(' \n')
    assert 'empty committed document' in cli(project, 'status', '--timeout', '.25', ok=False)


def test_observer_replays_formal_diagnostic_history_after_recovery_and_budget_change(project):
    pytest.importorskip('httpx')
    TestClient = pytest.importorskip('fastapi.testclient').TestClient
    from opc.observer.api import create_app

    cli(project, 'init', '--goal', 'Observe evidence', '--max-rounds', '1')
    scripted(project)
    cli(project, 'step')
    crash_step(project, 'after-result.md')

    endpoint = '/api/observer/v1/topics/research/publications'
    step = '.archa/topics/research/steps/step-01'
    with TestClient(create_app(project)) as client, ThreadPoolExecutor(max_workers=1) as executor:
        partial_result = client.get(endpoint)
        assert partial_result.status_code == 200
        assert partial_result.json()['publishing'] is True
        assert partial_result.json()['latest_seq'] == 0
        assert partial_result.json()['notifications'] == []

        crash_step(project, 'after-STATE.md')
        partial_review = client.get(endpoint, params={'after_seq': 0}).json()
        assert partial_review['publishing'] is True
        assert partial_review['latest_seq'] == 1
        assert partial_review['notifications'] == [dict(
            seq=1, round=1, kind='result', outcome={'kind': 'diagnostic'}, result_path=step + '/result.md')]

        waiter = executor.submit(client.get, endpoint, params={'after_seq': 0, 'timeout': 5})
        with pytest.raises(TimeoutError):
            waiter.result(timeout=.25)
        assert cli(project, 'step')['status'] == 'BUDGET_EXHAUSTED'
        assert [item['seq'] for item in waiter.result(timeout=3).json()['notifications']] == [1, 2]
        replay = client.get(endpoint, params={'after_seq': 1}).json()
        cursor = replay['latest_seq']
        assert cursor == 2
        assert replay['status'] == 'BUDGET_EXHAUSTED'
        assert replay['notifications'] == [dict(
            seq=2, round=1, kind='review', status='BUDGET_EXHAUSTED', decision_path=step + '/decision.json')]
        assert replay['timed_out'] is False

        assert cli(project, 'resume', '--add-rounds', '1', '--debug-probes')['probe_breakpoint']
        reconnected = client.get(endpoint, params={'after_seq': 1}).json()
        assert reconnected['status'] == 'IN_PROGRESS'
        assert reconnected['latest_seq'] == cursor
        assert reconnected['notifications'] == replay['notifications']
        assert client.get(endpoint, params={'after_seq': cursor}).json()['notifications'] == []

        cli(project, 'step')
        next_result = client.get(endpoint, params={'after_seq': cursor}).json()
        assert [(item['seq'], item['round'], item['kind']) for item in next_result['notifications']] == [
            (3, 2, 'result')]
        cli(project, 'step')
        next_review = client.get(endpoint, params={'after_seq': next_result['latest_seq']}).json()
        assert [(item['seq'], item['round'], item['kind']) for item in next_review['notifications']] == [
            (4, 2, 'review')]


def test_deployed_status_wait_returns_recovery_error_without_unfinished_review(project):
    cli(project, 'init', '--goal', 'Observe evidence', '--max-rounds', '1')
    scripted(project)
    cli(project, 'step')
    cli(project, 'step')
    crash_step(project, 'after-STATE.md')
    commit = project / '.archa/topics/research/steps/step-01/.staging.review.commit'
    (commit / 'cleanup-fault').mkdir()
    error = cli(project, 'step', ok=False)

    started = time.monotonic()
    waiting = cli(project, 'status', '--after-seq', '1', '--timeout', '5')

    assert time.monotonic() - started < 3
    assert waiting['error'] and waiting['error'] in error
    assert waiting['publishing'] is True
    assert waiting['latest_seq'] == 1
    assert waiting['notifications'] == []
    assert waiting['timed_out'] is False


def test_deployed_status_wait_returns_zero_round_terminal_state(project):
    cli(project, 'init', '--goal', 'Review existing evidence')
    command = '''import json, pathlib, sys
state = pathlib.Path(sys.argv[1])
state.write_text('The existing evidence answers the question.')
state.with_name('decision.json').write_text(json.dumps(dict(status='COMPLETED')))
'''
    (project / '.archa/workers.json').write_text(json.dumps({
        'expert': {'provider': 'custom', 'command': [sys.executable, '-c', command, '{state_file}']},
        'executor': custom(),
    }))
    assert cli(project, 'step')['status'] == 'COMPLETED'

    started = time.monotonic()
    waiting = cli(project, 'status', '--timeout', '5')

    assert time.monotonic() - started < 3
    assert waiting['status'] == 'COMPLETED'
    assert waiting['latest_seq'] == 0
    assert waiting['notifications'] == []
    assert waiting['timed_out'] is False
