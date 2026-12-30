"""Faults observed through deployed CLI and process ownership."""
import json
import subprocess
import sys
import time

import pytest

from opc.tests.test_topic_cli import cli, project
from opc.tests.test_dsh_provider import providers
from opc.tests.worker_fixture import attempt_file

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux process and resource-limit fault acceptance")


def native_project(project, monkeypatch, payload):
    cli(project, 'init', '--goal', 'Evidence')
    topic = project / '.archa/topics/research'
    (topic / 'GOAL.md').write_text('Evidence\n' + 'x' * 132000)
    providers(project, monkeypatch, 'dsh')
    binary = project / 'bin/dsh'
    binary.write_text(binary.read_text().replace('mode = os.environ.get', payload + '\nmode = os.environ.get'))
    return topic


def test_overlong_line_diagnostic_survives_later_output_and_probe_commits(project, monkeypatch):
    topic = native_project(project, monkeypatch, '''os.write(1, b'LONG:' + b'x' * (2 * 1024 * 1024))
# Wait on the public event file before writing enough output to bury its diagnosis.
events = next(pathlib.Path('.archa/topics/research/steps/step-01/.attempts').glob('*-expert/worker.events.jsonl'))
deadline = time.monotonic() + 10
while 'Trace incomplete' not in events.read_text():
    assert time.monotonic() < deadline
    time.sleep(.02)
os.write(2, b'\\n' + b'plain later output\\n' * 100000)''')
    assert cli(project, 'step')['next_action'] == 'executor'
    step = topic / 'steps/step-01'
    log = attempt_file(step, 'expert', 'worker.log')
    raw = log.read_bytes()
    assert b'LONG:' + b'x' * (2 * 1024 * 1024) in raw
    assert (step / 'probe.md').read_text() == 'Focused probe dsh'
    events = [json.loads(line) for line in attempt_file(step, 'expert', 'worker.events.jsonl').read_bytes().splitlines()]
    assert any(e['kind'] == 'diagnostic' and '1 MiB' in e['detail'] for e in events)
    assert events[-1]['title'] == 'completed'


def test_independent_results_use_native_call_id_without_retaining_calls(project, monkeypatch):
    topic = native_project(project, monkeypatch, '''print(json.dumps({'type':'tool_call','callId':'request-7','tool':'shell','input':{}}), flush=True)
print(json.dumps({'type':'tool_result','callId':'request-7','status':'completed','result':'done'}), flush=True)''')
    cli(project, 'step')
    events = [json.loads(line) for line in attempt_file(topic / 'steps/step-01', 'expert', 'worker.events.jsonl').read_text().splitlines()]
    assert events[2]['title'] == 'request-7 ended'


def test_final_drain_is_bounded_and_valid_probe_still_commits(project, monkeypatch):
    topic = native_project(project, monkeypatch, '''event = (json.dumps({'type':'tool_call','callId':'many','tool':'shell','input':{}}) + '\\n').encode()
for _ in range(1000): os.write(1, event * 1000)''')
    started = time.monotonic()
    assert cli(project, 'step')['next_action'] == 'executor'
    assert time.monotonic() - started < 8
    assert (topic / 'steps/step-01/probe.md').is_file()
    step = topic / 'steps/step-01'
    events = attempt_file(step, 'expert', 'worker.events.jsonl')
    assert 'finalization budget' in events.read_text()
    assert attempt_file(step, 'expert', 'worker.log').stat().st_size > 60_000_000


FLOOD = '''import subprocess
child = subprocess.Popen([sys.executable, '-c', "import pathlib,time; p=pathlib.Path('heartbeat');\\nwhile True: p.write_text(str(time.monotonic())); time.sleep(.01)"])
pathlib.Path('child.pid').write_text(str(child.pid))
event = (json.dumps({'type':'tool_call','callId':'old','tool':'flood','input':{}}) + '\\n').encode()
while True:
    os.write(1, event * 1000)
    os.write(2, b'raw stderr\\n' * 1000)
    pathlib.Path('ready').touch()
    time.sleep(.002)
'''


def wait_for(predicate, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.02)
    raise AssertionError('public observable did not reach expected state before deadline')


def assert_descendant_ended(project):
    from pathlib import Path
    pid = (project / 'child.pid').read_text()
    def ended():
        stat = Path('/proc') / pid / 'stat'
        return not stat.exists() or stat.read_text().split(') ')[1].startswith('Z')
    wait_for(ended)


@pytest.mark.parametrize('control', ['stop', 'timeout'])
def test_flood_stop_timeout_reaps_descendants_and_retry_is_clean(project, monkeypatch, control):
    topic = native_project(project, monkeypatch, FLOOD)
    if control == 'timeout':
        path = project / '.archa/workers.json'
        config = json.loads(path.read_text())
        config['expert']['timeout_seconds'] = 1
        path.write_text(json.dumps(config))
    process = subprocess.Popen([sys.executable, str(project / '.archa/archa.py'), 'step', '-p', str(project), '--topic', 'research'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        wait_for(lambda: (project / 'ready').exists())
        started = time.monotonic()
        if control == 'stop':
            assert cli(project, 'stop')['activity'] == 'idle'
        _, error = process.communicate(timeout=8)
        assert process.returncode != 0
        assert time.monotonic() - started < 8
        assert ('interrupted' if control == 'stop' else 'timed out') in error.decode()
        assert_descendant_ended(project)
        assert not (topic / 'steps/step-01/probe.md').exists()
        step = topic / 'steps/step-01'
        old_path = attempt_file(step, 'expert', 'worker.events.jsonl')
        old = old_path.read_text()
        providers(project, monkeypatch, 'dsh')
        assert cli(project, 'step')['next_action'] == 'executor'
        events = attempt_file(step, 'expert', 'worker.events.jsonl').read_text().splitlines()
        assert events[0] != old.splitlines()[0]
        assert old_path.read_text() == old
        assert [json.loads(e)['title'] for e in events] == ['started', 'completed']
        assert 'flood' not in attempt_file(step, 'expert', 'worker.log').read_text()
    finally:
        if process.poll() is None:
            cli(project, 'stop')
            process.communicate(timeout=10)


def test_os_event_write_failure_does_not_discard_valid_probe(project, monkeypatch):
    topic = native_project(project, monkeypatch, '''import resource
resource.prlimit(os.getppid(), resource.RLIMIT_FSIZE, (4096, 4096))
for n in range(40):
    print(json.dumps({'type':'tool_call','callId':str(n),'tool':'shell','input':{}}), flush=True)''')
    result = subprocess.run([sys.executable, str(project / '.archa/archa.py'), 'step', '-p', str(project), '--topic', 'research'], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert 'File too large' in result.stderr
    step = topic / 'steps/step-01'
    assert (step / 'probe.md').exists()
    assert 'File too large' in attempt_file(step, 'expert', 'worker.log').read_text()


def test_unwritable_raw_diagnostic_exposes_error_without_claiming_saved(project, monkeypatch):
    topic = native_project(project, monkeypatch, '''raw = next(pathlib.Path('.archa/topics/research/steps/step-01/.attempts').glob('*-expert/worker.log'))
raw.unlink()
raw.mkdir()
print('{"type":"tool_call"}', flush=True)''')
    result = subprocess.run([sys.executable, str(project / '.archa/archa.py'), 'step', '-p', str(project), '--topic', 'research'], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert 'log diagnostic failed:' in result.stderr
    assert 'Is a directory' in result.stderr
    assert (topic / 'steps/step-01/probe.md').exists()
