"""Crash at filesystem publication boundaries; restart the deployed CLI."""
from opc.tests.worker_fixture import attempt_file, custom
import json
import subprocess
import sys

import pytest

from opc.tests.test_topic_cli import cli, project, scripted


def crash_step(project, boundary):
    code = '''
import os, pathlib, sys
sys.path.insert(0, sys.argv[1])
from opc.cli import main
from opc.core import candidates
replace = os.replace
rename = pathlib.Path.rename
rmdir = pathlib.Path.rmdir
write = pathlib.Path.write_text
git = candidates.git
boundary = sys.argv[3]
def remove_worktree(cwd, *args, **kwargs):
    result = git(cwd, *args, **kwargs)
    if boundary == 'after-worktree-remove' and args[:2] == ('worktree', 'remove'): os._exit(73)
    return result
def move(source, target):
    name = pathlib.Path(source).name
    if boundary == 'before-' + name: os._exit(73)
    result = replace(source, target)
    if boundary == 'after-' + name: os._exit(73)
    return result
def promote(source, target):
    if boundary == 'before-commit': os._exit(73)
    result = rename(source, target)
    if boundary == 'after-commit': os._exit(73)
    return result
def remove(path):
    prepared = path.name.startswith('.staging') and path.name.endswith('.commit')
    if prepared and boundary == 'before-cleanup': os._exit(73)
    result = rmdir(path)
    if prepared and boundary == 'after-cleanup': os._exit(73)
    return result
def prepare(path, *args, **kwargs):
    if path.parent.name == ".staging.expert" and boundary == "before-prepare": os._exit(73)
    result = write(path, *args, **kwargs)
    if path.parent.name == ".staging.expert" and boundary == "after-prepare":
        write(path, "# Half-written draft")
        os._exit(73)
    return result
pathlib.Path.write_text = prepare
candidates.git = remove_worktree
os.replace = move
pathlib.Path.rename = promote
pathlib.Path.rmdir = remove
raise SystemExit(main(['step', '-p', sys.argv[2], '--topic', 'research']))
'''
    result = subprocess.run([sys.executable, '-c', code, str(project / '.archa/runtime'),
                             str(project), boundary], capture_output=True, text=True)
    assert result.returncode == 73, result.stderr


@pytest.mark.parametrize('boundary', ['after-commit', 'before-STATE.md', 'after-STATE.md',
                                      'before-probe.md', 'after-probe.md', 'before-cleanup'])
def test_restart_finishes_verified_expert_before_dispatch(project, boundary):
    cli(project, 'init', '--goal', 'Check evidence', '--max-rounds', '3')
    scripted(project)
    crash_step(project, boundary)
    topic = project / '.archa/topics/research'
    assert cli(project, 'status')['publishing'] is True
    # Any repeated Expert would fail: only the committed probe may be executed.
    config = {'expert': {'provider': 'custom',
        'command': [sys.executable, '-c', 'raise RuntimeError("replayed")'],
        'timeout_seconds': 5},
        'executor': custom()}
    (project / '.archa/workers.json').write_text(json.dumps(config))
    state = cli(project, 'step')
    assert state['completed_rounds'] == 1
    assert state['next_action'] == 'expert'
    assert state['publishing'] is False
    assert 'Prepared one focused evidence question' in (topic / 'STATE.md').read_text()
    assert 'Observed the current probe' in (topic / 'steps/step-01/result.md').read_text()


@pytest.mark.parametrize('boundary', ['before-commit', 'before-prepare', 'after-prepare'])
def test_restart_discards_unverified_expert_and_keeps_logs_and_originals(project, boundary):
    cli(project, 'init', '--goal', 'Check evidence')
    scripted(project)
    topic = project / '.archa/topics/research'
    old_state = (topic / 'STATE.md').read_text()
    crash_step(project, boundary)
    step = topic / 'steps/step-01'
    (step / 'original.txt').write_text('raw observation')
    assert (topic / 'STATE.md').read_text() == old_state
    assert cli(project, 'status')['completed_rounds'] == 0
    assert cli(project, 'step')['next_action'] == 'executor'
    assert (step / 'original.txt').read_text() == 'raw observation'
    assert attempt_file(step, 'expert', 'worker.log').exists()
    assert not (step / '.staging.expert').exists()


@pytest.mark.parametrize('terminal', ['COMPLETED', 'BLOCKED'])
@pytest.mark.parametrize('boundary', ['after-commit', 'after-STATE.md', 'before-cleanup'])
def test_restart_recovers_terminal_state_without_probe_or_worker(project, terminal, boundary):
    cli(project, 'init', '--goal', 'Check evidence')
    command = """import json, pathlib, sys
state, output = map(pathlib.Path, sys.argv[1:3])
state.write_text('Final evidence digested.')
(state.parent / 'decision.json').write_text(json.dumps(dict(status=sys.argv[3])))
if state != output:
    output.write_text('must not publish')
"""
    config = {'expert': {'provider': 'custom', 'command': [sys.executable, '-c', command, '{state_file}', '{output_file}', terminal],
                                 'timeout_seconds': 5},
                        'executor': custom()}
    (project / '.archa/workers.json').write_text(json.dumps(config))
    crash_step(project, boundary)
    (project / '.archa/workers.json').write_text('{}')  # Recovery must not call a Worker.
    status = cli(project, 'step')
    assert status['status'] == terminal
    assert status['completed_rounds'] == 0
    assert status['next_action'] == terminal.lower()
    assert not (project / '.archa/topics/research/steps/step-01/probe.md').exists()


@pytest.mark.parametrize('boundary', ['after-commit', 'before-outcome.json', 'after-outcome.json',
                                     'before-result.md', 'after-result.md', 'before-cleanup', 'after-cleanup'])
def test_executor_restart_finishes_prepared_result_without_rerunning_experiment(project, boundary):
    cli(project, 'init', '--goal', 'Check evidence', '--max-rounds', '1')
    scripted(project)
    cli(project, 'step')
    crash_step(project, boundary)
    showing = cli(project, 'status')
    complete = boundary == 'after-cleanup'
    assert showing['publishing'] is not complete
    assert showing['completed_rounds'] == int(complete)
    (project / '.archa/workers.json').write_text(json.dumps({
        'expert': custom(),
        'executor': {'provider': 'custom', 'command': [sys.executable, '-c', 'raise RuntimeError("replayed")']},
    }))
    status = cli(project, 'step')
    assert status['completed_rounds'] == 1 and status['status'] == 'BUDGET_EXHAUSTED'
    assert status['publishing'] is False
    step = project / '.archa/topics/research/steps/step-01'
    assert 'Observed the current probe' in (step / 'result.md').read_text()
    assert json.loads((step / 'outcome.json').read_text()) == {'kind': 'diagnostic'}
    receipt = json.loads(attempt_file(step, 'executor', 'receipt.json').read_text())
    assert receipt['publication'] == {
        'status': 'published',
        'materials': ['.archa/topics/research/steps/step-01/result.md',
                      '.archa/topics/research/steps/step-01/outcome.json'],
    }
    assert not (attempt_file(step, 'executor', 'receipt.json').parent / 'drafts').exists()


@pytest.mark.parametrize('boundary', ['before-decision.json', 'after-decision.json', 'before-STATE.md',
                                     'after-STATE.md', 'before-probe.md', 'after-probe.md',
                                     'before-cleanup', 'after-cleanup'])
def test_restart_finishes_normal_review_and_next_probe_before_execution(project, boundary):
    cli(project, 'init', '--goal', 'Check evidence', '--max-rounds', '2')
    scripted(project)
    cli(project, 'step')
    cli(project, 'step')
    crash_step(project, boundary)
    status = cli(project, 'status')
    assert status['publishing'] is (boundary != 'after-cleanup')
    assert status['completed_rounds'] == 1
    (project / '.archa/workers.json').write_text(json.dumps({
        'expert': {'provider': 'custom', 'command': [sys.executable, '-c', 'raise RuntimeError("replayed")']},
        'executor': custom(),
    }))
    assert cli(project, 'step')['completed_rounds'] == 2
    steps = project / '.archa/topics/research/steps'
    assert json.loads((steps / 'step-01/decision.json').read_text()) == {'status': 'IN_PROGRESS'}
    assert not (steps / 'step-02/decision.json').exists()


@pytest.mark.parametrize('terminal', ['COMPLETED', 'IN_PROGRESS', 'BLOCKED'])
def test_finalize_publication_recovers_without_an_experiment(project, terminal):
    cli(project, 'init', '--goal', 'Check evidence', '--max-rounds', '1')
    scripted(project)
    cli(project, 'step')
    cli(project, 'step')
    command = """import json, pathlib, sys
state = pathlib.Path(sys.argv[1])
state.write_text('Final evidence digested.')
(state.parent / 'decision.json').write_text(json.dumps(dict(status=sys.argv[2])))
"""
    (project / '.archa/workers.json').write_text(json.dumps({
        'expert': {'provider': 'custom', 'command': [sys.executable, '-c', command, '{state_file}', terminal]},
        'executor': custom(),
    }))
    crash_step(project, 'after-STATE.md')
    assert cli(project, 'status')['status'] == 'IN_PROGRESS'
    (project / '.archa/workers.json').write_text('{}')
    status = cli(project, 'step')
    expected = 'COMPLETED' if terminal == 'COMPLETED' else 'BUDGET_EXHAUSTED'
    assert status['status'] == expected and status['completed_rounds'] == 1
    topic = project / '.archa/topics/research'
    assert 'Final evidence digested.' in (topic / 'STATE.md').read_text()
    assert json.loads((topic / 'steps/step-01/decision.json').read_text()) == {'status': expected}
    receipt = json.loads(attempt_file(topic / 'steps/step-01', 'expert_finalize', 'receipt.json').read_text())
    assert receipt['publication'] == {
        'status': 'published',
        'materials': ['.archa/topics/research/STATE.md',
                      '.archa/topics/research/steps/step-01/decision.json'],
    }
    assert not (topic / 'steps/step-02').exists()


@pytest.mark.parametrize(('decision', 'probe', 'error'), [
    ('{}', 'Next question', 'invalid status'),
    ('{"status":"BUDGET_EXHAUSTED"}', 'Next question', 'invalid normal-turn status'),
    ('{"status":"IN_PROGRESS"}', '', 'probe.md'),
    ('{"status":"COMPLETED","verdict":{"decision":"accept","reason":"unfounded"}}', '',
     'unexpected verdict'),
])
def test_invalid_expert_draft_is_not_published_and_can_retry(project, decision, probe, error):
    cli(project, 'init', '--goal', 'Check evidence')
    state = project / '.archa/topics/research/STATE.md'
    old = state.read_bytes()
    script = project / 'expert.py'
    script.write_text("""import os, pathlib, sys
state, output = map(pathlib.Path, sys.argv[1:3])
state.write_text('Some initial understanding')
(state.parent / 'decision.json').write_text(os.environ['TEST_DRAFT_DECISION'])
if os.environ['TEST_DRAFT_PROBE']:
    output.write_text(os.environ['TEST_DRAFT_PROBE'])
""")
    config = {'expert': {'provider': 'custom',
                         'env': {'TEST_DRAFT_DECISION': decision, 'TEST_DRAFT_PROBE': probe},
                         'command': [sys.executable, str(script), '{state_file}', '{output_file}']},
              'executor': custom()}
    (project / '.archa/workers.json').write_text(json.dumps(config))
    assert error in cli(project, 'step', ok=False)
    assert state.read_bytes() == old
    status = cli(project, 'status')
    assert status['next_action'] == 'expert' and status['publishing'] is False
    scripted(project)
    assert cli(project, 'step')['next_action'] == 'executor'


def test_result_without_outcome_does_not_consume_round(project):
    cli(project, 'init', '--goal', 'Check evidence')
    scripted(project)
    cli(project, 'step')
    config = {'expert': custom(), 'executor': {'provider': 'custom',
        'command': [sys.executable, '-c', "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('Observation')",
                    '{output_file}']}}
    (project / '.archa/workers.json').write_text(json.dumps(config))
    assert 'outcome.json' in cli(project, 'step', ok=False)
    status = cli(project, 'status')
    assert status['completed_rounds'] == 0 and status['publishing'] is False
    assert status['next_action'] == 'executor'
