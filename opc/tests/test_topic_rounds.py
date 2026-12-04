"""Round scheduling through the deployed project-local CLI."""
import json

from opc.tests.worker_fixture import attempt_file, custom
from opc.tests.test_topic_cli import project, cli, scripted


def test_last_round_is_digested_without_dispatching_another_probe(project):
    cli(project, 'init', '--goal', 'Check evidence', '--max-rounds', '1')
    scripted(project)
    cli(project, 'step')
    cli(project, 'step')
    step = project / '.archa/topics/research/steps/step-01'
    before = attempt_file(step, 'expert', 'worker.log')
    original = before.read_text()
    result = cli(project, 'step')
    assert result['status'] == 'BUDGET_EXHAUSTED'
    assert result['completed_rounds'] == 1
    assert result['current_round'] == 1
    assert before.read_text() == original
    assert attempt_file(step, 'expert_finalize', 'worker.log').is_file()
    assert not step.with_name('step-02').exists()


def execute(project, command, *args, code):
    import subprocess
    import sys
    result = subprocess.run([sys.executable, str(project / '.archa/archa.py'), command,
                             '-p', str(project), '--topic', 'research', *args],
                            cwd=project, capture_output=True, text=True)
    assert result.returncode == code, (result.stdout, result.stderr)
    return json.loads(result.stdout)


def test_run_and_additional_budget_preserve_completed_rounds(project):
    cli(project, 'init', '--goal', 'Check evidence', '--max-rounds', '2')
    scripted(project)
    result = execute(project, 'run', code=5)
    assert result['completed_rounds'] == 2
    topic = project / '.archa/topics/research'
    original = (topic / 'steps/step-01/result.md').read_bytes()
    last_review = topic / 'steps/step-02/decision.json'
    old_review = last_review.read_bytes()
    result = execute(project, 'resume', '--add-rounds', '1', code=5)
    assert result['max_rounds'] == 3
    assert result['completed_rounds'] == 3
    assert (topic / 'steps/step-01/result.md').read_bytes() == original
    assert last_review.read_bytes() == old_review
    assert json.loads(old_review) == {'status': 'BUDGET_EXHAUSTED'}
    assert not (topic / 'steps/step-04').exists()
    assert execute(project, 'resume', code=5)['completed_rounds'] == 3
    assert 'positive integer' in cli(project, 'resume', '--add-rounds', '0', ok=False)


def test_goal_correction_replaces_only_pending_probe(project):
    cli(project, 'init', '--goal', 'Original question', '--max-rounds', '2')
    scripted(project)
    for _ in range(3):
        cli(project, 'step')
    assert cli(project, 'stop')['activity'] == 'idle'
    topic = project / '.archa/topics/research'
    completed = topic / 'steps/step-01'
    before = {p: p.read_bytes() for p in completed.iterdir() if p.is_file()}
    (topic / 'GOAL.md').write_text('Investigate weight loading')
    pending = topic / 'steps/step-02/probe.md'
    assert cli(project, 'status')['next_action'] == 'executor'
    pending.unlink()
    assert cli(project, 'status')['next_action'] == 'expert'
    result = execute(project, 'resume', code=5)
    assert result['completed_rounds'] == 2
    assert result['max_rounds'] == 2
    assert 'Investigate weight loading' in pending.read_text()
    assert 'Investigate weight loading' in pending.with_name('result.md').read_text()
    assert all(p.read_bytes() == body for p, body in before.items())


def test_diagnostic_round_publishes_and_reviews_at_distinct_boundaries(project):
    cli(project, 'init', '--goal', 'Check evidence', '--max-rounds', '1')
    worker(project, """
import json
finalize = prompt.startswith('Role: expert_finalize')
state.write_text('Final evidence digested.' if finalize else 'Prepared the diagnostic probe.')
(state.parent / 'decision.json').write_text(json.dumps({'status': 'IN_PROGRESS'}))
if not finalize:
    output.write_text('Inspect the evidence without changing the baseline.')
""")
    topic = project / '.archa/topics/research'
    step = topic / 'steps/step-01'
    after_probe = cli(project, 'step')
    assert after_probe['next_action'] == 'executor' and after_probe['completed_rounds'] == 0
    assert (topic / 'STATE.md').read_text() == (
        '# Exploration State\nSTATUS: IN_PROGRESS\nMAX_ROUNDS: 1\n\nPrepared the diagnostic probe.')
    assert not (step / 'decision.json').exists()

    after_result = cli(project, 'step')
    assert after_result['next_action'] == 'expert_finalize' and after_result['completed_rounds'] == 1
    assert json.loads((step / 'outcome.json').read_text()) == {'kind': 'diagnostic'}
    assert not (step / 'decision.json').exists()

    after_review = cli(project, 'step')
    assert after_review['status'] == 'BUDGET_EXHAUSTED' and after_review['completed_rounds'] == 1
    assert json.loads((step / 'decision.json').read_text()) == {'status': 'BUDGET_EXHAUSTED'}
    assert 'Final evidence digested.' in (topic / 'STATE.md').read_text()
    assert not step.with_name('step-02').exists()


def worker(project, body):
    import sys
    script = project / 'decisions.py'
    script.write_text('import json, sys\nfrom pathlib import Path\n'
                      'state, output, topic = map(Path, sys.argv[1:])\n'
                      'prompt = sys.stdin.read()\n' + body)
    (project / '.archa/workers.json').write_text(json.dumps({
        'expert': {'provider': 'custom', 'command': [sys.executable, str(script), '{state_file}', '{output_file}', '{topic_dir}'],
                   'timeout_seconds': 5},
        'executor': custom()}))


def test_blocked_topic_requires_explicit_resume_and_completed_topic_stays_closed(project):
    cli(project, 'init', '--goal', 'Verify the evidence')
    worker(project, """
assert 'alternative' in prompt
assert 'hypotheses' in prompt
assert 'conditions' in prompt
assert 'tests required by the goal' in prompt
status = 'COMPLETED' if (topic / 'conditions-ready').exists() else 'BLOCKED'
state.write_text('Need access to evidence; no alternative path.')
(state.parent / 'decision.json').write_text(json.dumps({'status': status}))
""")
    assert execute(project, 'run', code=4)['completed_rounds'] == 0
    topic = project / '.archa/topics/research'
    (topic / 'conditions-ready').touch()
    assert execute(project, 'run', code=4)['status'] == 'BLOCKED'
    assert execute(project, 'resume', code=0)['status'] == 'COMPLETED'
    assert cli(project, 'status')['completed_rounds'] == 0
    before = (topic / 'STATE.md').read_bytes()
    assert 'COMPLETED' in cli(project, 'resume', '--add-rounds', '1', ok=False)
    assert execute(project, 'run', code=0)['status'] == 'COMPLETED'
    assert (topic / 'STATE.md').read_bytes() == before
    assert not (topic / 'steps/step-01/probe.md').exists()


def test_domain_neutral_default_and_optional_pim_template(project):
    cli(project, 'init', '--goal', 'Trace a citation')
    topic = project / '.archa/topics/research'
    assert 'PIM' not in (topic / 'GOAL.md').read_text()
    assert 'simulator' not in (topic / 'STATE.md').read_text()
    cli(project, 'init', '--topic', 'hardware', '--goal', 'Check mapping', '--template', 'pim')
    goal = (topic.parent / 'hardware/GOAL.md').read_text()
    assert 'PIM' in goal
    assert 'Check mapping' in goal
    cli(project, 'init', '--topic', 'empty-pim', '--template', 'pim')
    assert 'GOAL.md is empty' in cli(project, 'step', '--topic', 'empty-pim', ok=False)


def test_finalize_can_complete_and_context_excludes_old_rounds_and_logs(project):
    cli(project, 'init', '--goal', 'Check evidence', '--max-rounds', '2')
    scripted(project)
    cli(project, 'step')
    cli(project, 'step')
    cli(project, 'step')
    cli(project, 'step')
    topic = project / '.archa/topics/research'
    (topic / 'steps/step-01/result.md').write_text('OLD_RESULT_MUST_NOT_BE_INJECTED')
    attempt_file(topic / 'steps/step-02', 'executor', 'worker.log').write_text('LOG_MUST_NOT_BE_INJECTED')
    worker(project, """
assert 'OLD_RESULT_MUST_NOT_BE_INJECTED' not in prompt
assert 'LOG_MUST_NOT_BE_INJECTED' not in prompt
assert '<previous_result>' in prompt and 'Observed the current probe' in prompt
assert 'Role: expert_finalize' in prompt
assert 'Finalization needs no new probe.' in prompt
state.write_text('Evidence supports the completion criteria.')
(state.parent / 'decision.json').write_text(json.dumps({'status': 'COMPLETED'}))
""")
    result = execute(project, 'run', code=0)
    assert result['status'] == 'COMPLETED'
    assert result['completed_rounds'] == 2
    assert not (topic / 'steps/step-03').exists()


def test_resume_reuses_absorbed_fact_and_negative_result_without_retry(project):
    cli(project, 'init', '--goal', 'Check evidence', '--max-rounds', '1')
    worker(project, """
text = (topic / 'STATE.md').read_text().partition('\\n\\n')[2]
assert 'Absorb each result once' in prompt
if '<previous_result>' in prompt and 'Unique fact: negative observation.' not in text:
    text += '\\nUnique fact: negative observation.\\n'
state.write_text(text)
(state.parent / 'decision.json').write_text(json.dumps({'status': 'IN_PROGRESS'}))
if state != output:
    output.write_text('Test the single mechanism')
""")
    import sys
    config_path = project / '.archa/workers.json'
    config = json.loads(config_path.read_text())
    config['executor'] = {'provider': 'custom', 'command': [sys.executable, '-c', """import json, pathlib, sys
output = pathlib.Path(sys.argv[1])
output.write_text('Negative observation: intervention did not improve the result.')
(output.parent / 'outcome.json').write_text(json.dumps(dict(kind='diagnostic')))
""", '{output_file}'],
                                   'timeout_seconds': 5}
    config_path.write_text(json.dumps(config))
    execute(project, 'run', code=5)
    topic = project / '.archa/topics/research'
    first = (topic / 'steps/step-01/result.md').read_bytes()
    execute(project, 'resume', '--add-rounds', '1', code=5)
    assert (topic / 'STATE.md').read_text().count('Unique fact: negative observation.') == 1
    assert (topic / 'steps/step-01/result.md').read_bytes() == first
    assert cli(project, 'status')['completed_rounds'] == 2


def test_run_failure_stops_once_without_domain_blocking(project):
    cli(project, 'init', '--goal', 'Check evidence')
    worker(project, """
with (topic / 'worker-effects').open('a') as f:
    f.write('started\\n')
raise SystemExit(7)
""")
    assert 'code 7' in cli(project, 'run', ok=False)
    topic = project / '.archa/topics/research'
    assert (topic / 'worker-effects').read_text() == 'started\n'
    status = cli(project, 'status')
    assert status['status'] == 'IN_PROGRESS'
    assert status['completed_rounds'] == 0


def test_legacy_result_remains_readable_but_cannot_be_continued(project):
    cli(project, 'init', '--goal', 'Inspect old evidence')
    topic = project / '.archa/topics/research'
    step = topic / 'steps/step-01'
    step.mkdir()
    (step / 'probe.md').write_text('Historical probe')
    (step / 'result.md').write_text('Historical result')
    assert cli(project, 'status')['completed_rounds'] == 1

    before = (topic / 'STATE.md').read_bytes()
    assert 'missing outcome.json' in cli(project, 'resume', '--add-rounds', '1', ok=False)
    assert (topic / 'STATE.md').read_bytes() == before
    assert not step.with_name('step-02').exists()


def test_lowered_budget_never_dispatches_committed_pending_probe(project):
    cli(project, 'init', '--goal', 'Check evidence', '--max-rounds', '3')
    scripted(project)
    for _ in range(3):
        cli(project, 'step')
    topic = project / '.archa/topics/research'
    state = topic / 'STATE.md'
    state.write_text(state.read_text().replace('MAX_ROUNDS: 3', 'MAX_ROUNDS: 1'))
    before = state.read_bytes()
    assert 'pending probe' in cli(project, 'run', ok=False)
    assert state.read_bytes() == before
    assert not (topic / 'steps/step-02/result.md').exists()
