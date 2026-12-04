"""Reading projections through the existing Observer HTTP boundary."""
import json
from pathlib import Path
import sys

import pytest
pytest.importorskip('fastapi')
pytest.importorskip('httpx')
from fastapi.testclient import TestClient
from opc.core.workspace import TopicWorkspace
from opc.observer.api import create_app
from opc.tests.test_topic_attempts import executor, pending_probe
from opc.tests.test_topic_cli import cli, project, scripted
from opc.tests.test_topic_recovery import crash_step


def test_p20_progress_follows_both_formal_publications(project):
    cli(project, 'init', '--goal', 'Measure Mul', '--max-rounds', '20')
    topic = project / '.archa/topics/research'
    for number in range(1, 21):
        step = topic / 'steps' / f'step-{number:02d}'
        step.mkdir()
        (step / 'probe.md').write_text(f'# Probe P{number}\n')
        if number == 20:
            break
        outcome = {'kind': 'diagnostic'}
        decision = {'status': 'IN_PROGRESS'}
        if number == 14:
            outcome = {'kind': 'candidate', 'baseline_ref': 'mul:initial', 'candidate_ref': 'mul:P14'}
            decision['verdict'] = {'decision': 'accept', 'reason': 'Earlier evidence'}
            decision['policy_state'] = {'low_gain_streak': 1}
        (step / 'result.md').write_text(f'# Result P{number}\n')
        (step / 'outcome.json').write_text(json.dumps(outcome))
        (step / 'decision.json').write_text(json.dumps(decision))

    handoff = '## Handoff\n\n- 12,448 cycles\n- Six golden cases passed.\n\n'
    verdict = {'decision': 'accept', 'reason': 'Improved 0.4797%.\nAll six cases were regression-free.'}
    script = project / 'p20_worker.py'
    script.write_text(f'''
import json, sys
from pathlib import Path
state, output = map(Path, sys.argv[1:])
if sys.stdin.read().startswith('Role: executor'):
    output.write_text('# P20 result\\n\\n' + {handoff!r} + '## Full evidence\\nRaw evidence.')
    (output.parent / 'outcome.json').write_text(json.dumps({{
        'kind': 'candidate', 'baseline_ref': 'mul:P14', 'candidate_ref': 'mul:P20',
    }}))
else:
    state.write_text('Reviewed the six cases.')
    (state.parent / 'decision.json').write_text(json.dumps({{
        'status': 'IN_PROGRESS', 'verdict': {verdict!r}, 'policy_state': {{'low_gain_streak': 2}},
    }}))
''')
    worker = {'provider': 'custom', 'command': [sys.executable, str(script), '{state_file}', '{output_file}']}
    (project / '.archa/workers.json').write_text(json.dumps({'expert': worker, 'executor': worker}))

    endpoint = '/api/observer/v1/topics/research'
    with TestClient(create_app(project)) as client:
        def progress(executed, reviewed, baseline, *, publishing=False):
            response = client.get(endpoint)
            assert response.status_code == 200
            detail = response.json()
            assert detail['completed_rounds'] == executed
            assert detail['reviewed_rounds'] == reviewed
            assert detail['baseline_ref'] == 'mul:' + baseline
            assert detail['publishing'] is publishing
            return detail

        crash_step(project, 'after-result.md')
        partial_result = progress(19, 19, 'P14', publishing=True)
        assert partial_result['pending_verdict'] is False
        assert partial_result['handoff'] is None

        crash_step(project, 'after-cleanup')
        published_result = progress(20, 19, 'P14')
        assert published_result['status'] == 'IN_PROGRESS'
        assert published_result['pending_verdict'] is True
        assert published_result['handoff'] == handoff
        assert published_result['verdict'] is None
        assert published_result['policy_state'] == {'low_gain_streak': 1}

        crash_step(project, 'after-STATE.md')
        partial_review = progress(20, 19, 'P14', publishing=True)
        for key in ('status', 'pending_verdict', 'handoff', 'verdict', 'policy_state'):
            assert partial_review[key] == published_result[key]

        cli(project, 'step')
        published_review = progress(20, 20, 'P20')
        assert published_review['pending_verdict'] is False
        assert published_review['verdict'] == verdict
        assert published_review['policy_state'] == {'low_gain_streak': 2}
        assert published_review['status'] == 'BUDGET_EXHAUSTED'

    report = Path(cli(project, 'report')['report']).read_text(encoding='utf-8')
    assert '**Reviewed rounds** 20' in report and '**Formal baseline** mul:P20' in report
    assert handoff in report and verdict['reason'] in report
    assert '"low_gain_streak": 2' in report
    assert 'The research objective was achieved.' not in report


def test_original_excerpts_and_missing_results(tmp_path):
    workspace = TopicWorkspace(tmp_path, 'reading')
    workspace.initialize('Original goal', 3)
    (workspace.path / 'GOAL.md').write_text('# Topic\n\nPreamble\n\n## Objective\n' + '界' * 241 + '\n## Other\nIgnore this')
    state = workspace.path / 'STATE.md'
    state.write_text(state.read_text() + '\n## Observations\n\nA   measured fact.\n\n## Empty\n')
    step = workspace.path / 'steps/step-01'
    step.mkdir()
    (step / 'probe.md').write_text('# ' + '题' * 121 + '\n\n- literal evidence\n```py\nprint(1)\n```')
    with TestClient(create_app(tmp_path)) as client:
        detail = client.get('/api/observer/v1/topics/reading').json()
        goal = next(m for m in detail['materials'] if m['name'] == 'GOAL.md')['excerpt']
        assert goal['text'] == '界' * 240 + '…'
        assert goal['truncated'] is True
        sections = next(m for m in detail['materials'] if m['name'] == 'STATE.md')['sections']
        assert next(s for s in sections if s['title'] == 'Observations')['text'] == 'A measured fact.'
        assert next(s for s in sections if s['title'] == 'Empty')['empty'] is True
        probe = detail['rounds'][0]['materials'][0]['excerpt']
        assert probe['title'] == '题' * 120 + '…'
        assert probe['title_truncated'] is True
        assert '- literal evidence' in probe['text']
        assert detail['rounds'][0]['completed'] is False
        (step / 'result.md').write_text('# Result\n')
        detail = client.get('/api/observer/v1/topics/reading').json()
        result = next(m for m in detail['rounds'][0]['materials'] if m['name'] == 'result.md')
        assert result['excerpt']['empty'] is True


def test_legacy_progress_is_unknown_in_status_observer_and_report(project):
    cli(project, 'init', '--goal', 'Read the historical experiment', '--max-rounds', '1')
    topic = project / '.archa/topics/research'
    state = topic / 'STATE.md'
    state.write_text(state.read_text().replace('IN_PROGRESS', 'BUDGET_EXHAUSTED'))
    step = topic / 'steps/step-01'
    step.mkdir()
    (step / 'probe.md').write_text('# Old investigation\n')
    (step / 'result.md').write_text('# Old result\n\nRecorded 42 cycles.\n')
    (step / 'candidate.json').write_text(json.dumps({'decision': 'reject', 'reason': 'Old reason'}))

    status = cli(project, 'status')
    with TestClient(create_app(project)) as client:
        response = client.get('/api/observer/v1/topics/research')
        assert response.status_code == 200
        for progress in (status, response.json()):
            assert progress['completed_rounds'] == 1
            for field in ('reviewed_rounds', 'pending_verdict', 'baseline_ref', 'handoff', 'verdict'):
                assert progress[field] is None
            assert 'policy_state' not in progress

    report = Path(cli(project, 'report')['report']).read_text(encoding='utf-8')
    assert '**Executed rounds** 1 / 1' in report
    assert '**Reviewed rounds** unknown' in report
    assert '**Pending candidate verdict** unknown' in report
    assert '**Formal baseline** unknown' in report
    assert '**Latest Handoff** unknown' in report
    assert '**Latest verdict** unknown' in report
    assert '42 cycles' in report and 'Old reason' not in report


def test_publication_keeps_partial_result_and_review_out_of_materials(project):
    cli(project, 'init', '--goal', 'Inspect evidence', '--max-rounds', '1')
    scripted(project)
    cli(project, 'step')
    crash_step(project, 'after-result.md')
    prefix = '/api/observer/v1'
    topic = '.archa/topics/research'
    step = topic + '/steps/step-01'
    with TestClient(create_app(project)) as client:
        detail = client.get(prefix + '/topics/research').json()
        assert detail['publishing'] and detail['completed_rounds'] == 0
        first = detail['rounds'][0]
        assert first['completed'] is False
        assert {item['name'] for item in first['materials']} == {'probe.md'}
        result = client.get(prefix + '/materials', params={'path': step + '/result.md'})
        assert result.status_code == 404

        crash_step(project, 'after-STATE.md')
        detail = client.get(prefix + '/topics/research').json()
        assert detail['publishing'] and detail['status'] == 'IN_PROGRESS'
        assert detail['rounds'][0]['completed'] is True
        assert 'decision.json' not in {item['name'] for item in detail['rounds'][0]['materials']}
        assert 'STATE.md' not in {item['name'] for item in detail['materials']}
        decision = client.get(prefix + '/materials', params={'path': step + '/decision.json'})
        assert decision.status_code == 404

        assert cli(project, 'step')['status'] == 'BUDGET_EXHAUSTED'
        detail = client.get(prefix + '/topics/research').json()
        assert detail['publishing'] is False
        assert 'decision.json' in {item['name'] for item in detail['rounds'][0]['materials']}


@pytest.mark.parametrize('route', ['materials', 'topics/research'])
def test_observer_never_exposes_state_replaced_during_a_request(project, monkeypatch, route):
    cli(project, 'init', '--goal', 'Inspect evidence', '--max-rounds', '1')
    scripted(project)
    cli(project, 'step')
    cli(project, 'step')
    relative = '.archa/topics/research/STATE.md'
    state = project / relative
    read = Path.open
    state_reads = 0
    trigger_read = 1 if route == 'materials' else 2

    def open_file(path, *args, **kwargs):
        nonlocal state_reads
        mode = args[0] if args else kwargs.get('mode', 'r')
        # The detail route reads the STATE header before reading its excerpt.
        if path == state and mode == ('rb' if route == 'materials' else 'r'):
            state_reads += 1
            if state_reads == trigger_read:
                crash_step(project, 'after-STATE.md')
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', open_file)
    with TestClient(create_app(project)) as client:
        response = client.get('/api/observer/v1/' + route, params={'path': relative})
    assert state_reads >= trigger_read
    if route == 'materials':
        assert response.status_code == 404
    else:
        assert response.status_code == 200
        detail = response.json()
        assert detail['publishing'] and detail['status'] == 'IN_PROGRESS'
        assert 'STATE.md' not in {item['name'] for item in detail['materials']}


def test_observer_exposes_each_failed_attempt_and_resolves_latest_trace(project):
    pending_probe(project)
    executor(project, """
import pathlib, sys
output = pathlib.Path(sys.argv[1])
repair = 'repair delivery' in sys.stdin.read()
if not repair:
    output.write_text('Measured exactly 21 samples.')
print('repair raw output' if repair else 'original raw output')
(output.parent / 'outcome.json').write_text('still broken' if repair else '{')
""")
    assert 'outcome.json' in cli(project, 'step', ok=False)
    prefix = '/api/observer/v1'
    with TestClient(create_app(project)) as client:
        response = client.get(prefix + '/topics/research')
        assert response.status_code == 200
        detail = response.json()
        assert detail['completed_rounds'] == 0
        round_ = detail['rounds'][0]
        original, repair = (item for item in round_['attempts'] if item['role'] == 'executor')
        assert round_['latest_attempt'] == repair['id']
        assert next(item for item in round_['logs'] if item['role'] == 'executor')['path'] == repair['log']['path']

        def text(material):
            response = client.get(prefix + '/materials', params={'path': material['path']})
            assert response.status_code == 200
            return response.json()['text']

        for attempt, raw, control in [(original, 'original raw output', '{'),
                                      (repair, 'repair raw output', 'still broken')]:
            assert attempt['repair'] == (attempt is repair)
            assert raw in text(attempt['log'])
            receipt = json.loads(text(attempt['receipt']))
            assert receipt['worker'] == {'status': 'completed', 'exit_code': 0}
            assert receipt['publication']['status'] == 'failed'
            assert 'outcome.json' in receipt['publication']['error']
            drafts = {item['name']: text(item) for item in attempt['drafts']}
            assert drafts == {'outcome.json': control, 'result.md': 'Measured exactly 21 samples.'}
            assert attempt['published'] == []
        assert 'Check unique evidence' in text(original['prompt'])
        assert 'Check unique evidence' not in text(repair['prompt'])
        assert 'repair delivery' in text(repair['prompt'])

        url = prefix + '/topics/research/steps/1/events'
        old = client.get(url, params={'role': 'executor', 'attempt': original['id']}).json()
        last = client.get(url, params={'role': 'executor'}).json()
        assert old['stream'] and last['stream'] and old['stream'] != last['stream']
        assert last == client.get(url, params={'role': 'executor', 'attempt': repair['id']}).json()
        assert 'completed' in text(original['trace'])
        assert client.get(url, params={'role': 'expert', 'attempt': repair['id']}).status_code == 404
        private = repair['receipt']['path'].replace('receipt.json', 'credentials.json')
        (project / private).write_text('private data')
        assert client.get(prefix + '/materials', params={'path': private}).status_code == 403
