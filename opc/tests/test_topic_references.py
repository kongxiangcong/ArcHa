"""Referenced candidates and baseline handoff through the deployed CLI."""
import json
import sys

import pytest

from opc.tests.test_topic_cli import cli, project
from opc.tests.test_topic_recovery import crash_step
from opc.tests.worker_fixture import attempt_file


INITIAL = 'artifacts/initial'
FIRST = 'artifacts/first'
SECOND = 'artifacts/second'


def configure(project):
    cli(project, 'init', '--goal', f'Measure configurations starting with {INITIAL}', '--max-rounds', '4')
    topic = project / '.archa/topics/research'
    (topic / 'artifacts').mkdir()
    for ref, content in [(INITIAL, 'initial config'), (FIRST, 'first config'), (SECOND, 'second config')]:
        (topic / ref).write_text(content)
    script = project / 'reference_worker.py'
    script.write_text('''
import json, sys
from pathlib import Path

topic, state, output = map(Path, sys.argv[1:])
prompt = sys.stdin.read()
request = json.loads((topic / 'request.json').read_text())
if prompt.startswith('Role: expert'):
    state.write_text('The test observed the requested configuration.')
    decision = {'status': 'IN_PROGRESS'}
    if 'verdict' in request:
        decision['verdict'] = {'decision': request['verdict'], 'reason': 'Tested configuration'}
    (state.parent / 'decision.json').write_text(json.dumps(decision))
    output.write_text('Try the next isolated configuration.')
else:
    (output.parent.parent / 'worker-started').touch()
    baseline = next((line.removeprefix('Current baseline: ') for line in prompt.splitlines()
                     if line.startswith('Current baseline: ')), None)
    output.write_text(f'Baseline received: {baseline}')
    (output.parent / 'outcome.json').write_text(json.dumps(request['outcome']))
''')
    worker = {'provider': 'custom', 'command': [sys.executable, str(script), '{topic_dir}',
                                               '{state_file}', '{output_file}']}
    (project / '.archa/workers.json').write_text(json.dumps(dict(expert=worker, executor=worker)))
    return topic


def request(topic, **data):
    (topic / 'request.json').write_text(json.dumps(data))


def candidate(baseline, ref):
    return {'kind': 'candidate', 'baseline_ref': baseline, 'candidate_ref': ref}


def test_accepted_reference_reaches_next_executor(project):
    topic = configure(project)
    first = candidate(INITIAL, FIRST)
    request(topic, outcome=first)
    cli(project, 'step')  # first probe
    assert cli(project, 'step')['completed_rounds'] == 1
    steps = topic / 'steps'
    assert json.loads((steps / 'step-01/outcome.json').read_text()) == first
    request(topic, verdict='accept', outcome={'kind': 'diagnostic'})
    assert cli(project, 'step')['next_action'] == 'executor'
    review = attempt_file(steps / 'step-02', 'expert', 'prompt.md').read_text()
    assert f'<outcome>\n{json.dumps(first)}\n</outcome>' in review
    assert f'Resolve local baseline_ref and candidate_ref relative to {topic}.' in review
    assert cli(project, 'step')['completed_rounds'] == 2
    assert (steps / 'step-02/result.md').read_text() == f'Baseline received: {FIRST}'


@pytest.mark.parametrize('accept_first', [False, True])
def test_rejected_reference_leaves_baseline_for_next_executor(project, accept_first):
    topic = configure(project)
    request(topic, outcome=candidate(INITIAL, FIRST))
    cli(project, 'step')
    cli(project, 'step')
    round_number, baseline = 1, INITIAL
    if accept_first:
        request(topic, verdict='accept', outcome=candidate(FIRST, SECOND))
        cli(project, 'step')
        cli(project, 'step')
        round_number, baseline = 2, FIRST
    request(topic, verdict='reject', outcome={'kind': 'diagnostic'})
    cli(project, 'step')
    cli(project, 'step')
    steps = topic / 'steps'
    rejected = json.loads((steps / f'step-{round_number:02d}/decision.json').read_text())
    assert rejected['verdict']['decision'] == 'reject'
    assert (steps / f'step-{round_number + 1:02d}/result.md').read_text() == f'Baseline received: {baseline}'


def test_missing_accepted_artifact_prevents_next_executor_dispatch(project):
    topic = configure(project)
    request(topic, outcome=candidate(INITIAL, FIRST))
    cli(project, 'step')
    cli(project, 'step')
    request(topic, verdict='accept', outcome={'kind': 'diagnostic'})
    cli(project, 'step')
    (topic / FIRST).unlink()

    error = cli(project, 'step', ok=False)
    assert 'current baseline: referenced artifact is missing' in error and FIRST in error
    assert not (topic / 'steps/step-02/worker-started').exists()
    assert cli(project, 'status')['completed_rounds'] == 1


@pytest.mark.parametrize(('baseline', 'ref', 'detail'), [
    ('  ', FIRST, 'baseline_ref: expected a nonempty reference'),
    (INITIAL, None, 'candidate_ref: expected a nonempty reference'),
    (INITIAL, INITIAL, 'baseline_ref and candidate_ref must be distinct'),
    (INITIAL, 'artifacts/./initial', 'baseline_ref and candidate_ref must be distinct'),
    ('artifacts/missing-base', FIRST, 'baseline_ref: referenced artifact is missing'),
    (INITIAL, 'artifacts/missing-candidate', 'candidate_ref: referenced artifact is missing'),
])
def test_invalid_candidate_references_prevent_result_publication(project, baseline, ref, detail):
    topic = configure(project)
    request(topic, outcome=candidate(baseline, ref))
    cli(project, 'step')
    assert detail in cli(project, 'step', ok=False)
    assert cli(project, 'status')['completed_rounds'] == 0
    assert not (topic / 'steps/step-01/outcome.json').exists()


@pytest.mark.parametrize('verdict,baseline,wrong_baseline', [
    ('accept', FIRST, INITIAL),
    ('reject', INITIAL, FIRST),
])
def test_candidate_must_use_the_confirmed_baseline(project, verdict, baseline, wrong_baseline):
    topic = configure(project)
    request(topic, outcome=candidate(INITIAL, FIRST))
    cli(project, 'step')
    cli(project, 'step')
    request(topic, verdict=verdict, outcome=candidate(wrong_baseline, SECOND))
    cli(project, 'step')

    error = cli(project, 'step', ok=False)
    assert f"baseline_ref {wrong_baseline!r} must match confirmed baseline {baseline!r}" in error
    assert cli(project, 'status')['completed_rounds'] == 1
    assert not (topic / 'steps/step-02/result.md').exists()


def test_external_reference_is_handed_off_without_local_resolution(project):
    topic = configure(project)
    reference = 's3://experiments/tested-config'
    request(topic, outcome=candidate(INITIAL, reference))
    cli(project, 'step')
    cli(project, 'step')
    request(topic, verdict='accept', outcome={'kind': 'diagnostic'})
    cli(project, 'step')
    cli(project, 'step')
    assert (topic / 'steps/step-02/result.md').read_text() == f'Baseline received: {reference}'


@pytest.mark.parametrize('boundary', ['before-outcome.json', 'after-outcome.json',
                                      'before-decision.json', 'after-decision.json'])
def test_recovery_holds_publication_while_referenced_artifact_is_missing(project, boundary):
    topic = configure(project)
    request(topic, outcome=candidate(INITIAL, FIRST))
    cli(project, 'step')
    if boundary.endswith('decision.json'):
        cli(project, 'step')
        request(topic, verdict='accept', outcome={'kind': 'diagnostic'})
    crash_step(project, boundary)
    (topic / FIRST).unlink()

    error = cli(project, 'step', ok=False)
    assert 'candidate_ref: referenced artifact is missing' in error and FIRST in error
    assert cli(project, 'status')['publishing'] is True

    (topic / FIRST).write_text('first config')
    if boundary.endswith('outcome.json'):
        request(topic, verdict='accept', outcome={'kind': 'diagnostic'})
        assert cli(project, 'step')['next_action'] == 'executor'
    else:
        assert cli(project, 'step')['completed_rounds'] == 2
        assert (topic / 'steps/step-02/result.md').read_text() == f'Baseline received: {FIRST}'
    assert cli(project, 'status')['publishing'] is False
