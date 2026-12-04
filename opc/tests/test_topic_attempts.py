"""Targeted delivery repair through the deployed topic CLI."""
import json
import subprocess
import sys
import time

import pytest
from opc.tests.test_topic_cli import cli, project, scripted
from opc.tests.test_topic_rounds import worker
from opc.tests.worker_fixture import attempt_file


def executor(project, program, **options):
    config_path = project / '.archa/workers.json'
    config = json.loads(config_path.read_text())
    config['executor'] = {
        'provider': 'custom',
        'command': [sys.executable, '-c', program.replace('{', '{{').replace('}', '}}'),
                    '{output_file}', '{topic_dir}'],
        **options,
    }
    config_path.write_text(json.dumps(config))


def pending_probe(project):
    cli(project, 'init', '--goal', 'Check unique evidence', '--max-rounds', '1')
    scripted(project)
    cli(project, 'step')
    return project / '.archa/topics/research'


def test_executor_repairs_missing_outcome_in_place_and_keeps_original_observation(project):
    topic = pending_probe(project)
    executor(project, """
import pathlib, sys
output, topic = map(pathlib.Path, sys.argv[1:])
prompt = sys.stdin.read()
if 'repair delivery' in prompt:
    assert '<goal>' not in prompt and 'Check unique evidence' not in prompt
    assert 'outcome.json' in prompt and str(output) in prompt
    assert output.read_bytes() == b'Correctness check failed\\r\\nObserved 21 samples.\\r\\n'
    (output.parent / 'outcome.json').write_text('{"kind": "diagnostic"}')
else:
    with (topic / 'expensive-experiment').open('a') as experiment:
        experiment.write('measured\\n')
    output.write_bytes(b'Correctness check failed\\r\\nObserved 21 samples.\\r\\n')
""")
    status = cli(project, 'step')
    assert status['completed_rounds'] == 1
    assert status['next_action'] == 'expert_finalize'
    assert (topic / 'expensive-experiment').read_text() == 'measured\n'
    step = topic / 'steps/step-01'
    assert (step / 'result.md').read_bytes() == b'Correctness check failed\r\nObserved 21 samples.\r\n'
    assert json.loads((step / 'outcome.json').read_text()) == {'kind': 'diagnostic'}
    original, repaired = sorted((step / '.attempts').glob('*-executor'))
    assert (original / 'drafts/result.md').read_bytes() == (step / 'result.md').read_bytes()
    receipt = json.loads((repaired / 'receipt.json').read_text())
    assert receipt['repair'] and receipt['publication']['status'] == 'published'
    assert receipt['publication']['materials'] == ['.archa/topics/research/steps/step-01/result.md',
                                                   '.archa/topics/research/steps/step-01/outcome.json']
    assert not (repaired / 'drafts').exists()


def test_expert_repairs_malformed_decision_without_resubmitting_probe(project):
    cli(project, 'init', '--goal', 'Check unique evidence')
    worker(project, """
decision = state.with_name('decision.json')
if 'repair delivery' in prompt:
    assert 'decision.json' in prompt and 'Check unique evidence' not in prompt
    assert state.read_text() == 'A cognitive fact about the samples.'
    assert output.read_text() == 'Check the boundary of the observation.'
    decision.write_text(json.dumps({'status': 'IN_PROGRESS'}))
else:
    state.write_text('A cognitive fact about the samples.')
    output.write_text('Check the boundary of the observation.')
    decision.write_text('{')
""")
    result = cli(project, 'step')
    assert result['next_action'] == 'executor' and result['completed_rounds'] == 0
    topic = project / '.archa/topics/research'
    assert (topic / 'STATE.md').read_text().endswith('A cognitive fact about the samples.')
    assert (topic / 'steps/step-01/probe.md').read_text() == 'Check the boundary of the observation.'


def test_executor_repairs_staged_supporting_evidence_without_rerunning(project):
    topic = pending_probe(project)
    executor(project, """
import pathlib, sys
output, topic = map(pathlib.Path, sys.argv[1:])
prompt = sys.stdin.read()
evidence = output.with_name('measurements.txt')
if 'Task: repair delivery' in prompt:
    assert 'undeclared' in prompt and str(evidence) in prompt
    evidence.rename(output.parent.parent / evidence.name)
else:
    with (topic / 'experiment-runs').open('a') as runs:
        runs.write('measured\\n')
    output.write_bytes(b'Observed 21 samples. See measurements.txt.\\r\\n')
    output.with_name('outcome.json').write_text('{"kind":"diagnostic"}')
    evidence.write_text('Raw observations')
""")
    status = cli(project, 'step')
    step = topic / 'steps/step-01'
    assert status['completed_rounds'] == 1 and not status['publishing']
    assert (topic / 'experiment-runs').read_text() == 'measured\n'
    assert (step / 'result.md').read_bytes() == b'Observed 21 samples. See measurements.txt.\r\n'
    assert (step / 'measurements.txt').read_text() == 'Raw observations'
    receipt = json.loads(attempt_file(step, 'executor', 'receipt.json').read_text())
    assert receipt['repair'] and receipt['publication']['status'] == 'published'


def test_expert_extra_staged_evidence_cannot_block_publication_recovery(project):
    topic = pending_probe(project)
    cli(project, 'step')
    worker(project, """
evidence = state.with_name('measurements.txt')
if 'Task: repair delivery' in prompt:
    assert 'undeclared' in prompt and str(evidence) in prompt
    assert 'Do not include verdict' in prompt
    evidence.rename(state.parent.parent / evidence.name)
else:
    assert 'Do not run the next experiment' in prompt
    assert 'Do not include verdict' in prompt
    state.write_text('The observations establish a boundary. See measurements.txt.')
    state.with_name('decision.json').write_text('{"status":"COMPLETED"}')
    evidence.write_text('Existing observations')
""")
    status = cli(project, 'step')
    step = topic / 'steps/step-01'
    assert status['status'] == 'COMPLETED' and not status['publishing']
    assert status['reviewed_rounds'] == 1
    assert (step / 'measurements.txt').read_text() == 'Existing observations'
    assert (topic / 'STATE.md').read_text().endswith('The observations establish a boundary. See measurements.txt.')
    receipt = json.loads(attempt_file(step, 'expert_finalize', 'receipt.json').read_text())
    assert receipt['repair'] and receipt['publication']['status'] == 'published'


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux orphan Worker recovery')
def test_controller_interruption_during_repair_preserves_drafts_without_publishing(project):
    topic = pending_probe(project)
    executor(project, """
import pathlib, sys, time
output, topic = map(pathlib.Path, sys.argv[1:])
if 'repair delivery' in sys.stdin.read():
    (output.parent / 'outcome.json').write_text('interrupted repair draft')
    (topic / 'repair-active').touch()
    time.sleep(30)
else:
    output.write_text('Measured exactly 21 samples.')
""")
    process = subprocess.Popen([sys.executable, str(project / '.archa/archa.py'), 'step',
                                '-p', str(project), '--topic', 'research'],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 5
        while not (topic / 'repair-active').exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(.02)
        assert (topic / 'repair-active').exists()
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)
    step = topic / 'steps/step-01'
    first, repair = sorted((step / '.attempts').glob('*-executor'))
    assert (first / 'drafts/result.md').read_text() == 'Measured exactly 21 samples.'
    assert not (step / 'result.md').exists()
    assert cli(project, 'status')['completed_rounds'] == 0

    scripted(project)
    assert cli(project, 'step')['completed_rounds'] == 1
    receipt = json.loads((repair / 'receipt.json').read_text())
    assert receipt['worker'] == {'status': 'interrupted', 'exit_code': None}
    assert receipt['publication']['status'] == 'interrupted'
    assert (repair / 'drafts/outcome.json').read_text() == 'interrupted repair draft'
    assert 'Observed the current probe' in (step / 'result.md').read_text()
    assert not json.loads(attempt_file(step, 'executor', 'receipt.json').read_text())['repair']
