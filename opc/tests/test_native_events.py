"""Native log projection from installed invocations."""
import json
from opc.tests.test_topic_cli import TELEMETRY_WRITE_FAULT, cli, faulted_step, project
from opc.tests.worker_fixture import attempt_file
from opc.tests.test_dsh_provider import providers


def events_for(project):
    attempts = project / '.archa/topics/research/steps/step-01/.attempts'
    files = sorted(attempts.glob('*-expert/worker.events.jsonl'))
    if not files:
        return []
    lines = files[-1].read_bytes().splitlines(keepends=True)
    return [json.loads(line) for line in lines if line.endswith(b'\n')]


def test_dsh_native_tools_reach_trace_without_becoming_research(project, monkeypatch):
    cli(project, 'init', '--goal', 'Evidence')
    topic = project / '.archa/topics/research'
    (topic / 'GOAL.md').write_text('Evidence\n' + 'x' * 132000)
    providers(project, monkeypatch, 'dsh')
    binary = project / 'bin/dsh'
    source = binary.read_text()
    source = source.replace("mode = os.environ.get", '''print('plain text', flush=True)
print('{"type":"unknown","tool":"invented"}', flush=True)
print(json.dumps({'type':'tool_call','callId':'one','tool':'shell','input':{'command':'echo 中文'}}, ensure_ascii=False), flush=True)
print(json.dumps({'type':'tool_result','callId':'one','status':'completed','result':'中文'}), flush=True)
print(json.dumps({'type':'status','phase':'step_end','usage':{'inputTokens':12,'outputTokens':3}}), flush=True)
mode = os.environ.get''')
    binary.write_text(source)
    assert cli(project, 'step')['next_action'] == 'executor'
    events = events_for(project)
    assert [e['kind'] for e in events] == ['lifecycle', 'tool', 'tool', 'usage', 'lifecycle']
    assert [e['status'] for e in events[1:3]] == ['running', 'ok']
    assert 'one' in events[2]['title']
    assert '中文' in events[1]['detail']
    assert 'inputTokens' in events[3]['detail']
    assert events[-1]['title'] == 'completed'
    assert [e['seq'] for e in events] == list(range(1, 6))
    assert 'plain text' in attempt_file(topic / 'steps/step-01', 'expert', 'worker.log').read_text()


def test_codex_live_partial_unicode_and_final_tail(project, monkeypatch):
    import subprocess
    import sys
    import time
    cli(project, 'init', '--goal', 'Evidence')
    topic = project / '.archa/topics/research'
    (topic / 'GOAL.md').write_text('Evidence\n' + 'x' * 132000)
    providers(project, monkeypatch, 'codex')
    binary = project / 'bin/codex'
    binary.write_text(binary.read_text().replace("mode = os.environ.get", '''payload = json.dumps({'type':'item.started','item':{'id':'c1','type':'command_execution','command':'echo 中文','status':'in_progress'}}, ensure_ascii=False).encode()
cut = payload.index('中'.encode()) + 1
os.write(1, payload[:cut])
time.sleep(.3)
os.write(1, payload[cut:] + b'\\n')
while not pathlib.Path('release').exists(): time.sleep(.02)
print(json.dumps({'type':'item.completed','item':{'id':'c1','type':'command_execution','command':'echo 中文','status':'completed','exit_code':0}}), flush=True)
os.write(1, json.dumps({'type':'turn.completed','usage':{'input_tokens':10,'output_tokens':2,'cached_input_tokens':0}}).encode())
mode = os.environ.get'''))
    process = subprocess.Popen([sys.executable, str(project / '.archa/archa.py'), 'step', '-p', str(project), '--topic', 'research'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            events = events_for(project)
            if len(events) > 1:
                break
            time.sleep(.03)
        assert [e['kind'] for e in events] == ['lifecycle', 'tool']
        assert '中文' in events[1]['detail']
        assert process.poll() is None
        (project / 'release').touch()
        out, err = process.communicate(timeout=10)
        assert process.returncode == 0, err
        events = events_for(project)
        assert [e['kind'] for e in events] == ['lifecycle', 'tool', 'tool', 'usage', 'lifecycle']
    finally:
        (project / 'release').touch()
        process.communicate(timeout=10)


def test_malformed_native_event_marks_incomplete_but_commits_probe(project, monkeypatch):
    cli(project, 'init', '--goal', 'Evidence')
    topic = project / '.archa/topics/research'
    (topic / 'GOAL.md').write_text('Evidence\n' + 'x' * 132000)
    providers(project, monkeypatch, 'dsh')
    binary = project / 'bin/dsh'
    binary.write_text(binary.read_text().replace("mode = os.environ.get", "print('{\"type\":\"tool_call\"}', flush=True)\nmode = os.environ.get"))
    assert cli(project, 'step')['next_action'] == 'executor'
    events = events_for(project)
    assert 'native event extraction' in events[1]['detail']
    assert [e['kind'] for e in events] == ['lifecycle', 'diagnostic', 'lifecycle']
    assert events[-1]['title'] == 'completed'
    assert (topic / 'steps/step-01/probe.md').is_file()


def test_unwritable_events_still_publish_native_probe(project, monkeypatch):
    cli(project, 'init', '--goal', 'Evidence')
    topic = project / '.archa/topics/research'
    (topic / 'GOAL.md').write_text('Evidence\n' + 'x' * 132000)
    providers(project, monkeypatch, 'dsh')
    step = topic / 'steps/step-01'
    result = faulted_step(project, TELEMETRY_WRITE_FAULT)
    assert result.returncode == 0, result.stderr
    events = events_for(project)
    assert events == [] and 'Telemetry incomplete' in attempt_file(step, 'expert', 'worker.log').read_text()
    assert 'Diagnostic only' in attempt_file(step, 'expert', 'worker.log').read_text()
    assert (step / 'probe.md').is_file()


def test_custom_native_looking_json_stays_raw(project):
    import sys
    cli(project, 'init', '--goal', 'Evidence')
    script = project / 'custom.py'
    script.write_text('''import json, pathlib, sys
state, output = map(pathlib.Path, sys.argv[1:])
state.write_text('Initial observations')
state.with_name('decision.json').write_text(json.dumps({'status': 'IN_PROGRESS'}))
output.write_text('A valid probe')
print('{"type":"tool_call","callId":"fake","tool":"invented","input":{}}')
''')
    config = {'expert': {'provider':'custom', 'command':[sys.executable, str(script), '{state_file}', '{output_file}']}, 'executor': {'provider':'codex'}}
    (project / '.archa/workers.json').write_text(json.dumps(config))
    cli(project, 'step')
    events = events_for(project)
    assert [e['kind'] for e in events] == ['lifecycle', 'lifecycle']
    assert 'invented' in attempt_file(project / '.archa/topics/research/steps/step-01', 'expert', 'worker.log').read_text()


def test_codex_recovers_after_malformed_and_overlong_lines_and_records_usage(project, monkeypatch):
    cli(project, 'init', '--goal', 'Evidence')
    topic = project / '.archa/topics/research'
    (topic / 'GOAL.md').write_text('Evidence\n' + 'x' * 132000)
    providers(project, monkeypatch, 'codex')
    binary = project / 'bin/codex'
    binary.write_text(binary.read_text().replace("mode = os.environ.get", '''print('{"type":"turn.completed","usage":"bad"}', flush=True)
os.write(1, b'BIG:' + b'x' * (1100 * 1024) + b'\\n')
print('stderr warning line', file=sys.stderr, flush=True)
print(json.dumps({'type':'item.started','item':{'id':'c1','type':'command_execution','command':'pytest','status':'in_progress'}}), flush=True)
print(json.dumps({'type':'item.completed','item':{'id':'c1','type':'command_execution','command':'pytest','status':'completed','exit_code':0}}), flush=True)
print(json.dumps({'type':'turn.completed','usage':{'input_tokens':1200,'cached_input_tokens':900,'output_tokens':150}}), flush=True)
mode = os.environ.get'''))
    assert cli(project, 'step')['next_action'] == 'executor'
    step = topic / 'steps/step-01'
    events = events_for(project)
    kinds = [e['kind'] for e in events]
    assert 'diagnostic' in kinds and 'tool' in kinds and 'usage' in kinds
    assert 'stderr warning line' in attempt_file(step, 'expert', 'worker.stderr.log').read_text()
    assert 'stderr warning line' not in attempt_file(step, 'expert', 'worker.log').read_text()
    receipt = json.loads(attempt_file(step, 'expert', 'receipt.json').read_text())
    assert receipt['usage'] == {'input_tokens': 1200, 'cached_input_tokens': 900, 'output_tokens': 150, 'turns': 1}
    assert isinstance(receipt['elapsed_seconds'], float) and receipt['elapsed_seconds'] >= 0
    report = (topic / 'PROGRESS_LOG.md')
    cli(project, 'report')
    assert 'Recorded token usage' in report.read_text() and '75.0% cached' in report.read_text()


def test_codex_transient_rate_limit_retries_cleanly_and_honors_config(project, monkeypatch):
    import os
    import subprocess
    import sys
    import time

    cli(project, 'init', '--goal', 'Evidence')
    topic = project / '.archa/topics/research'
    binary = project / 'bin/codex'
    binary.parent.mkdir(exist_ok=True)
    binary.write_text('#!' + sys.executable + '\n' + '''import json, os, pathlib, re, sys
prompt = sys.stdin.read()
counter = pathlib.Path('.archa/topics/research/calls.txt')
count = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(count))
state = pathlib.Path(re.search(r'Write the cognitive body to (.+?)\\. ArcHa', prompt)[1])
probe = pathlib.Path(re.search(r'write one probe to (.+)\\.', prompt)[1])
mode = os.environ.get('FAIL_MODE', 'transient')
if mode == 'transient' and count == 1:
    probe.write_text('stale partial probe from rate-limited attempt')
    print('HTTP 429 Too Many Requests; retry-after: 0.05', file=sys.stderr, flush=True)
    sys.exit(1)
if mode == 'permanent':
    print('authentication failed: invalid api key', file=sys.stderr, flush=True)
    sys.exit(1)
if mode == 'slow_cooldown' and count == 1:
    (pathlib.Path('.archa/topics/research') / 'cooling').touch()
    print('HTTP 429 Too Many Requests', file=sys.stderr, flush=True)
    sys.exit(1)
state.write_text('Recovered cleanly after retry.')
state.with_name('decision.json').write_text(json.dumps({'status': 'IN_PROGRESS'}))
probe.write_text('Clean probe from attempt ' + str(count))
print(json.dumps({'type':'turn.completed','usage':{'input_tokens':500,'cached_input_tokens':200,'output_tokens':50}}), flush=True)
''')
    binary.chmod(0o755)
    monkeypatch.setenv('PATH', str(binary.parent) + os.pathsep + os.environ['PATH'])

    config_path = project / '.archa/workers.json'
    config_path.write_text(json.dumps({
        'expert': {'provider': 'codex', 'max_transient_retries': 2, 'retry_delay_seconds': 0.05,
                   'env': {'FAIL_MODE': 'transient'}},
        'executor': {'provider': 'codex'},
    }))
    assert cli(project, 'step')['next_action'] == 'executor'
    step = topic / 'steps/step-01'
    attempts = sorted((step / '.attempts').glob('*-expert'))
    assert len(attempts) == 2
    assert '429' in (attempts[0] / 'worker.stderr.log').read_text()
    assert json.loads((attempts[0] / 'receipt.json').read_text())['publication']['status'] == 'failed'
    assert not (attempts[1] / 'worker.stderr.log').exists()
    assert (step / 'probe.md').read_text() == 'Clean probe from attempt 2'

    # Non-transient failure does not retry.
    cli(project, 'init', '--topic', 'perm', '--goal', 'Evidence')
    config_path.write_text(json.dumps({
        'expert': {'provider': 'codex', 'max_transient_retries': 2, 'retry_delay_seconds': 0.05,
                   'env': {'FAIL_MODE': 'permanent'}},
        'executor': {'provider': 'codex'},
    }))
    assert 'code 1' in cli(project, 'step', '--topic', 'perm', ok=False)
    assert len(list((project / '.archa/topics/perm/steps/step-01/.attempts').glob('*-expert'))) == 1

    # Invalid retry config options are rejected by check.
    for bad in (
        {'provider': 'codex', 'max_transient_retries': -1},
        {'provider': 'codex', 'max_transient_retries': 11},
        {'provider': 'codex', 'retry_delay_seconds': 0},
        {'provider': 'dsh', 'max_transient_retries': 1},
    ):
        config_path.write_text(json.dumps({'expert': bad, 'executor': {'provider': 'codex'}}))
        assert cli(project, 'check', ok=False)

    # Stop interrupts transient retry cooldown cooperatively.
    cli(project, 'init', '--topic', 'cool', '--goal', 'Evidence')
    config_path.write_text(json.dumps({
        'expert': {'provider': 'codex', 'max_transient_retries': 2, 'retry_delay_seconds': 30,
                   'env': {'FAIL_MODE': 'slow_cooldown'}},
        'executor': {'provider': 'codex'},
    }))
    (topic / 'calls.txt').unlink(missing_ok=True)
    proc = subprocess.Popen([sys.executable, str(project / '.archa/archa.py'), 'step',
                             '-p', str(project), '--topic', 'cool'],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 5
        while not (topic / 'cooling').exists() and time.monotonic() < deadline:
            time.sleep(.02)
        assert (topic / 'cooling').exists()
        started = time.monotonic()
        assert cli(project, 'stop', '--topic', 'cool')['activity'] == 'idle'
        _, err = proc.communicate(timeout=5)
        assert proc.returncode != 0 and 'stop requested' in err
        assert time.monotonic() - started < 5
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate(timeout=5)
