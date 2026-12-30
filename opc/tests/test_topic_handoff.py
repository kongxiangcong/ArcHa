"""Inspect the prompts actually dispatched by the deployed topic CLI."""
import json

import pytest

from opc.tests.test_topic_cli import cli, project, scripted
from opc.tests.test_topic_candidates import git, setup
from opc.tests.worker_fixture import attempt_file


P19_HANDOFF = """## Handoff

With a single destination write transaction and AGU-only changes, no viable candidate emerged.
```sh
# Keep the original command for reproduction
## This comment is part of the example
```
Reopen this branch if split destination writes are authorized as independent legal transactions.
See the P19 result and write-timing.txt for the exclusion evidence.
"""
P19_PROBE = 'Keep a single destination write transaction and change only the AGU.'
P19_DETAIL = 'The destination transaction claim blocked the early switch in the write timing.'


@pytest.mark.parametrize('has_handoff', [True, False])
def test_p19_review_preserves_the_negative_result_boundary(project, has_handoff):
    budget = 20 if has_handoff else 19
    cli(project, 'init', '--goal', 'Study the early switch within the authorized transaction design.',
        '--max-rounds', str(budget))
    scripted(project)
    topic = project / '.archa/topics/research'
    for number in range(1, 19):
        step = topic / 'steps' / f'step-{number:02d}'
        step.mkdir()
        (step / 'probe.md').write_text('Prior probe')
        (step / 'result.md').write_text('Historical result sentinel')
        (step / 'outcome.json').write_text('{"kind":"diagnostic"}')
        decision = {'status': 'IN_PROGRESS'}
        if number == 17:
            decision['policy_state'] = {'low_gain_streak': 2}
        (step / 'decision.json').write_text(json.dumps(decision))

    reviewed = topic / 'steps/step-19'
    reviewed.mkdir()
    (reviewed / 'probe.md').write_text(P19_PROBE)
    body = '# Result\n\n'
    if has_handoff:
        body += P19_HANDOFF + '\n'
    body += '## Evidence\n\n' + P19_DETAIL + '\n\n'
    if not has_handoff:
        body += 'Reopen if split destination writes are authorized. See write-timing.txt.\n'
    (reviewed / 'result.md').write_text(body)
    (reviewed / 'outcome.json').write_text('{"kind":"diagnostic"}')
    (reviewed / 'write-timing.txt').write_text('P19 original timing evidence sentinel')

    cli(project, 'step')
    role, dispatch = ('expert', reviewed.with_name('step-20')) if has_handoff else ('expert_finalize', reviewed)
    prompt = attempt_file(dispatch, role, 'prompt.md').read_text()
    assert f'Remaining rounds: {budget - 19}' in prompt
    assert '<policy_state>\n{"low_gain_streak": 2}\n</policy_state>' in prompt
    assert '<outcome>\n{"kind": "diagnostic"}\n</outcome>' in prompt
    assert 'Replace superseded findings and cite the source round' in prompt
    assert str(reviewed / 'result.md') in prompt and str(reviewed / 'probe.md') in prompt
    assert 'write-timing.txt' in prompt and (reviewed / 'write-timing.txt').is_file()
    assert 'Historical result sentinel' not in prompt and 'P19 original timing evidence sentinel' not in prompt
    if has_handoff:
        assert f'<handoff>\n{P19_HANDOFF}</handoff>' in prompt
        assert P19_PROBE not in prompt and P19_DETAIL not in prompt
    else:
        assert 'Handoff missing' in prompt
        assert f'<previous_probe>\n{P19_PROBE}\n</previous_probe>' in prompt
        assert f'<previous_result>\n{body.rstrip()}\n</previous_result>' in prompt


def test_executor_gets_the_confirmed_git_baseline_and_handoff_contract(project):
    topic = setup(project, 3)
    ref = json.loads((topic / '.git-worktrees').read_text())['ref']
    initial = git(project, 'rev-parse', ref)
    (topic / 'RUNBOOK.md').write_text('Run cheap comparison-tool import readiness check.')

    cli(project, 'step')
    cli(project, 'step')
    step = topic / 'steps/step-01'
    executor = attempt_file(step, 'executor', 'prompt.md').read_text()
    assert f'Current baseline: {initial}' in executor
    assert '## Handoff' in executor and 'reopen conditions' in executor and 'evidence paths' in executor
    assert 'readiness check' in executor and 'record the command and outcome' in executor
    assert str(topic / 'RUNBOOK.md') in executor and (topic / 'RUNBOOK.md').read_text() not in executor

    tested = json.loads((step / 'candidate.json').read_text())
    cli(project, 'step')  # accepts the first candidate
    expert = attempt_file(step.with_name('step-02'), 'expert', 'prompt.md').read_text()
    assert '<outcome>\n{"kind": "candidate"}\n</outcome>' in expert
    assert f'commit {tested["commit"]}, base {initial}, patch {step / "candidate.patch"}' in expert
    assert str(project / '.archa/worktrees' / tested['id']) in expert and '<policy_state>' not in expert

    cli(project, 'step')
    cli(project, 'step')  # accepts the second candidate and selects a read-only probe
    baseline = git(project, 'rev-parse', ref)
    assert baseline != initial
    cli(project, 'step')
    readonly = attempt_file(step.with_name('step-03'), 'executor', 'prompt.md').read_text()
    assert 'Read-only probe' in readonly and f'Current baseline: {baseline}' in readonly
    assert 'readiness check' not in readonly


def test_probe_selection_and_revision_leave_settled_evidence_on_disk(project):
    cli(project, 'init', '--goal', 'Test the authorization boundary', '--max-rounds', '3')
    scripted(project)
    topic = project / '.archa/topics/research'
    goal = topic / 'GOAL.md'
    goal.write_text(goal.read_text().replace('## Environment entry\n', '## Environment entry\n\nUse the comparison fixture.\n'))
    (topic / 'RUNBOOK.md').write_text('Long command and case table sentinel')

    assert cli(project, 'run', '--debug-probes')['probe_breakpoint']
    first = topic / 'steps/step-01'
    prompt = attempt_file(first, 'expert', 'prompt.md').read_text()
    assert 'Remaining rounds: 3' in prompt and 'Plan from the Environment entry in GOAL' in prompt
    assert 'Use the comparison fixture.' in prompt and '<state>' in prompt
    assert str(topic / 'RUNBOOK.md') in prompt and 'Long command and case table sentinel' not in prompt

    cli(project, 'step')
    cli(project, 'step')
    second = first.with_name('step-02')
    pending = second / 'probe.md'
    pending.write_text('Unique pending probe question')
    prior_review = (first / 'decision.json').read_bytes()

    cli(project, 'revise', '--feedback', 'Follow the observed timing boundary')
    prompt = attempt_file(second, 'expert_revise', 'prompt.md').read_text()
    assert 'Remaining rounds: 2' in prompt and 'Carry forward the current cognition' in prompt
    assert '<current_probe>\nUnique pending probe question\n</current_probe>' in prompt
    assert '<user_direction>\nFollow the observed timing boundary\n</user_direction>' in prompt
    assert '<previous_result>' not in prompt and '<handoff>' not in prompt and '<outcome>' not in prompt
    assert (first / 'decision.json').read_bytes() == prior_review

    pending.unlink()
    cli(project, 'step')
    prompt = attempt_file(second, 'expert', 'prompt.md').read_text()
    assert 'Remaining rounds: 2' in prompt and 'Plan from the Environment entry in GOAL' in prompt
    assert '<current_probe>' not in prompt and '<user_direction>' not in prompt and '<outcome>' not in prompt
    assert (first / 'decision.json').read_bytes() == prior_review


def test_static_prefix_order_shared_context_and_read_anchors(project):
    cli(project, 'init', '--goal', 'Optimize scheduling pass', '--max-rounds', '2')
    scripted(project)
    topic = project / '.archa/topics/research'
    (topic / 'CONTEXT.md').write_text('Invariant: SRAM cap is 4 MiB.\n')
    (topic / 'RUNBOOK.md').write_text('Runbook line 1\nRunbook line 2\n')
    (project / 'src').mkdir()
    (project / 'src/sched.py').write_text('line1\nline2\nline3\nline4\nline5\n')
    (project.parent / 'outside.txt').write_text('TOP_SECRET_OUTSIDE\n')

    cli(project, 'step')
    step = topic / 'steps/step-01'
    expert_prompt = attempt_file(step, 'expert', 'prompt.md').read_text()
    assert expert_prompt.startswith('Role: expert\n')
    assert (expert_prompt.index('<role_instructions>') < expert_prompt.index('<goal>')
            < expert_prompt.index('<shared_context>') < expert_prompt.index('<state>')
            < expert_prompt.index('Remaining rounds:'))
    assert 'Invariant: SRAM cap is 4 MiB.' in expert_prompt

    (step / 'probe.md').write_text(
        '# Probe\n'
        'READ: src/sched.py:2-4\n'
        'READ: RUNBOOK.md:1-1\n'
        'READ: ../outside.txt\n'
        'READ: missing.py\n'
        '```markdown\n'
        'READ: src/sched.py:1-1\n'
        '```\n'
    )
    cli(project, 'step')
    exec_prompt = attempt_file(step, 'executor', 'prompt.md').read_text()
    assert exec_prompt.startswith('Role: executor\n')
    assert (exec_prompt.index('<role_instructions>') < exec_prompt.index('<goal>')
            < exec_prompt.index('<shared_context>') < exec_prompt.index('<state>')
            < exec_prompt.index('Write the result to ') < exec_prompt.index('<probe>')
            < exec_prompt.index('<read_context>'))
    assert '--- src/sched.py:2-4 ---\nline2\nline3\nline4' in exec_prompt
    assert '--- RUNBOOK.md:1-1 ---\nRunbook line 1' in exec_prompt
    assert 'TOP_SECRET_OUTSIDE' not in exec_prompt
    assert '../outside.txt (read on demand:' in exec_prompt
    assert 'missing.py (read on demand: file not found)' in exec_prompt
    assert '--- src/sched.py:1-1 ---' not in exec_prompt

    # Oversized CONTEXT.md degrades to path reference instead of inlining.
    (topic / 'CONTEXT.md').write_text('x' * 20000)
    cli(project, 'step')
    next_expert = attempt_file(topic / 'steps/step-02', 'expert', 'prompt.md').read_text()
    assert '<shared_context>' not in next_expert
    assert 'exceeds 16384 bytes inline limit' in next_expert
