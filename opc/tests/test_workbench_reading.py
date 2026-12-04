"""Reading projections through the existing Observer HTTP boundary."""
import json

from fastapi.testclient import TestClient
from opc.core.workspace import TopicWorkspace
from opc.observer.api import create_app
from opc.tests.test_topic_cli import cli, project, scripted
from opc.tests.test_topic_attempts import executor, pending_probe
from opc.tests.test_topic_recovery import crash_step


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
