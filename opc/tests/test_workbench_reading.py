"""Reading projections through the existing Observer HTTP boundary."""
from fastapi.testclient import TestClient
from opc.core.workspace import TopicWorkspace
from opc.observer.api import create_app
from opc.tests.test_topic_cli import cli, project, scripted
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
