"""Exercise real Git worktrees through the deployed file protocol."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from opc.tests.test_topic_cli import cli, project
from opc.tests.test_topic_recovery import crash_step


def git(project, *args):
    return subprocess.check_output(['git', '-C', str(project), *args]).decode().strip()


def setup(project, count):
    git(project, 'init', '-q')
    (project / 'source').write_text('original')
    git(project, 'add', 'source')
    git(project, '-c', 'user.name=test', '-c', 'user.email=test@example.org',
        'commit', '-qm', 'initial')
    (project / 'source').write_text('user edits')
    cli(project, 'init', '--git-worktrees', '--goal', 'Measure edits', '--max-rounds', str(count))
    topic = project / '.archa/topics/research'
    script = project / 'worker.py'
    script.write_text("""
import json, sys
from pathlib import Path
topic, state, output, cwd = map(Path, sys.argv[1:])
assert cwd == Path.cwd()
step = output.parent.parent
number = int(step.name[5:])
prompt = sys.stdin.read()
if 'Task: repair delivery' in prompt:
    # The requested verdict is still invalid. Preserve all drafts for the failed repair.
    sys.exit()
if prompt.startswith('Role: expert'):
    state.write_text((topic / 'STATE.md').read_text().partition('\\n\\n')[2])
    decision = {'status': 'IN_PROGRESS'}
    if 'Review the retained candidate' in prompt:
        with (topic / 'reviews').open('a') as f:
            f.write('review\\n')
        state.write_text(state.read_text() + '\\nEvidence reviewed.\\n')
        decision['verdict'] = json.loads((topic / 'choice').read_text())
        decision['policy_state'] = {'low_yield_streak': 2}
    (state.parent / 'decision.json').write_text(json.dumps(decision))
    if state != output:
        mode = 'read-only' if number == 3 else 'git-worktree'
        output.write_text('WORKSPACE: ' + mode + '\\nProbe')
else:
    source = cwd / 'source'
    original = source.read_text()
    if number != 3 and not (topic / 'unchanged').is_file():
        assert cwd != topic.parents[2]
        source.write_text(str(number))
        (cwd / 'binary').write_bytes(bytes([0, number, 255]))
        if (topic / 'lock-index').is_file():
            admin = Path((cwd / '.git').read_text().split(': ', 1)[1].strip())
            (admin / 'index.lock').touch()
    if number == 1 and (topic / 'regression').is_file():
        (step / 'golden.txt').write_text('actual=7 expected=6\\n')
        output.write_text('Observed 90 cycles vs baseline 100 cycles. Golden failed: golden.txt\\n')
    else:
        output.write_text(original)
    kind = 'diagnostic' if number == 3 or (topic / 'diagnostic').is_file() else 'candidate'
    (output.parent / 'outcome.json').write_text(json.dumps({'kind': kind}))
""")
    worker = {'provider': 'custom', 'command': [sys.executable, str(script),
              '{topic_dir}', '{state_file}', '{output_file}', '{workdir}']}
    (project / '.archa/workers.json').write_text(json.dumps(dict(expert=worker, executor=worker)))
    choose(topic, 'accept')
    return topic


def choose(topic, decision, reason='measured effect'):
    (topic / 'choice').write_text(json.dumps(dict(decision=decision, reason=reason)))


def record(step):
    return json.loads((step / 'candidate.json').read_text())


def test_mixed_rounds_and_final_baseline(project):
    topic = setup(project, 4)
    initial = git(project, 'rev-parse', 'HEAD')
    ref = json.loads((topic / '.git-worktrees').read_text())['ref']
    steps = [topic / 'steps' / f'step-{n:02d}' for n in range(1, 5)]
    for index, step in enumerate(steps):
        if index == 2:
            choose(topic, 'reject')
        cli(project, 'step')  # review previous and propose
        cli(project, 'step')  # execute
        if index == 2:
            assert not (step / 'candidate.json').exists()
            assert (step / 'result.md').read_text() == 'user edits'
        else:
            data = record(step)
            wt = project / '.archa/worktrees' / data['id']
            assert wt.is_dir()
            assert (step / 'result.md').read_text() == ('original' if index == 0 else '1')
            assert 'GIT binary patch' in (step / 'candidate.patch').read_text()
    choose(topic, 'accept')
    assert cli(project, 'step')['status'] == 'BUDGET_EXHAUSTED'
    accepted, rejected, final = [record(steps[n]) for n in (0, 1, 3)]
    assert accepted['commit'] == rejected['base'] == final['base']
    assert json.loads((steps[1] / 'decision.json').read_text())['verdict']['decision'] == 'reject'
    assert rejected['resolved'] and set(rejected) == {'id', 'base', 'ready', 'commit', 'resolved'}
    assert final['commit'] == git(project, 'rev-parse', ref)
    assert git(project, 'rev-parse', 'HEAD') == initial
    assert (project / 'source').read_text() == 'user edits'
    assert not list((project / '.archa/worktrees').iterdir())
    replay = project.parent / 'replay'
    git(project, 'worktree', 'add', '--detach', str(replay), rejected['base'])
    git(replay, 'apply', '--index', str(steps[1] / 'candidate.patch'))
    assert git(replay, 'write-tree') == git(project, 'rev-parse', rejected['commit'] + '^{tree}')


@pytest.mark.parametrize('decision', ['accept', 'reject'])
def test_cleanup_failure_resumes_same_final_decision(project, decision):
    topic = setup(project, 1)
    cli(project, 'step')
    cli(project, 'step')
    step = topic / 'steps/step-01'
    wt = project / '.archa/worktrees' / record(step)['id']
    choose(topic, decision, '')
    assert 'nonempty reason' in cli(project, 'step', ok=False)
    assert wt.exists() and 'decision' not in record(step)
    choose(topic, decision)
    git(project, 'worktree', 'lock', '--reason', 'keep for inspection', str(wt))
    assert 'locked' in cli(project, 'step', ok=False)
    assert wt.exists() and not (step / 'decision.json').exists()
    status = cli(project, 'status')
    assert status['publishing'] and status['next_action'] == 'publishing'
    assert status['current_round'] == 1 and 'locked' in status['error']
    reviews = (topic / 'reviews').read_text()
    choose(topic, 'invalid')
    git(project, 'worktree', 'unlock', str(wt))
    cli(project, 'resume', ok=False)  # budget exhausted
    assert cli(project, 'status')['status'] == 'BUDGET_EXHAUSTED'
    assert (topic / 'reviews').read_text() == reviews
    assert not wt.exists() and record(step)['resolved']
    assert json.loads((step / 'decision.json').read_text())['verdict']['decision'] == decision


@pytest.mark.parametrize('boundary', ['after-update-ref', 'after-remove'])
def test_killed_publisher_finishes_without_second_review(project, boundary):
    topic = setup(project, 2)
    cli(project, 'step')
    cli(project, 'step')
    step = topic / 'steps/step-01'
    crash = """
import os, sys
sys.path.insert(0, sys.argv[1])
from opc.core import candidates
from opc.core.engine import TopicEngine
original = candidates.git
def git(cwd, *args, **kwargs):
    result = original(cwd, *args, **kwargs)
    if ((args[0] == 'update-ref' and sys.argv[3] == 'after-update-ref') or
        (args[:2] == ('worktree', 'remove') and sys.argv[3] == 'after-remove')):
        os._exit(73)
    return result
candidates.git = git
TopicEngine(sys.argv[2], 'research').step()
"""
    result = subprocess.run([sys.executable, '-c', crash, str(project / '.archa/runtime'),
                             str(project), boundary])
    assert result.returncode == 73
    receipt = record(step)
    assert not (step / 'decision.json').exists() and 'resolved' not in receipt
    assert not (step.parent / 'step-02/probe.md').exists()
    ref = json.loads((topic / '.git-worktrees').read_text())['ref']
    assert git(project, 'rev-parse', ref) == receipt['commit']
    publishing = cli(project, 'status')
    assert publishing['publishing'] and publishing['pending_verdict'] is True
    assert publishing['baseline_ref'] == receipt['base']
    assert publishing['reviewed_rounds'] == 0 and publishing['verdict'] is None
    choose(topic, 'invalid')
    recovered = cli(project, 'step')  # finish original publication and execute the second probe
    assert recovered['baseline_ref'] == receipt['commit']
    assert recovered['reviewed_rounds'] == 1
    assert (topic / 'reviews').read_text() == 'review\n'
    assert record(step)['resolved']
    assert json.loads((step / 'decision.json').read_text())['verdict']['reason'] == 'measured effect'
    assert (step.parent / 'step-02/result.md').read_text() == '1'


def test_replaced_worktree_at_same_path_is_preserved(project):
    topic = setup(project, 1)
    cli(project, 'step')
    cli(project, 'step')
    step = topic / 'steps/step-01'
    data = record(step)
    wt = project / '.archa/worktrees' / data['id']
    git(project, 'worktree', 'remove', str(wt))
    git(project, 'worktree', 'add', '--detach', str(wt), data['commit'])
    choose(topic, 'reject')
    assert 'no longer belongs' in cli(project, 'step', ok=False)
    assert wt.is_dir() and not record(step).get('resolved')
    assert (step / 'result.md').is_file() and (step / 'candidate.patch').is_file()


def test_diagnostic_cannot_hide_retained_git_candidate(project):
    topic = setup(project, 1)
    cli(project, 'step')
    (topic / 'diagnostic').touch()
    assert 'unresolved Git candidate' in cli(project, 'step', ok=False)
    step = topic / 'steps/step-01'
    wt = project / '.archa/worktrees' / record(step)['id']
    assert (wt / 'source').read_text() == '1'
    assert cli(project, 'status')['completed_rounds'] == 0
    assert not (step / 'outcome.json').exists() and not (step / 'result.md').exists()


@pytest.mark.parametrize('boundary', ['after-commit', 'after-worktree-remove', 'after-outcome.json'])
def test_unchanged_git_worktree_can_publish_a_diagnostic_and_recover(project, boundary):
    topic = setup(project, 1)
    (topic / 'diagnostic').touch()
    (topic / 'unchanged').touch()
    cli(project, 'step')
    crash_step(project, boundary)
    step = topic / 'steps/step-01'
    original = record(step)
    assert cli(project, 'status')['publishing']
    (topic / 'unchanged').unlink()  # A repeated Executor would modify its source.
    status = cli(project, 'step')

    assert status['status'] == 'BUDGET_EXHAUSTED' and status['reviewed_rounds'] == 1
    assert not status['publishing'] and status['baseline_ref'] == original['base']
    assert record(step) == {**original, 'resolved': True}
    assert not (project / '.archa/worktrees' / original['id']).exists()
    assert json.loads((step / 'outcome.json').read_text()) == {'kind': 'diagnostic'}
    assert (step / 'result.md').read_text() == 'original'
    assert not (step / 'candidate.patch').exists()


def test_reject_recovery_waits_for_confirmed_git_baseline(project):
    topic = setup(project, 2)
    (topic / 'regression').touch()
    cli(project, 'step')
    cli(project, 'step')
    steps = topic / 'steps'
    step = steps / 'step-01'
    data = record(step)
    ref = json.loads((topic / '.git-worktrees').read_text())['ref']
    choose(topic, 'reject', 'correctness regression despite speedup')
    crash_step(project, 'after-commit')
    git(project, 'update-ref', ref, data['commit'])

    assert 'private Git baseline' in cli(project, 'step', ok=False)
    assert cli(project, 'status')['publishing']
    assert not (steps / 'step-02/probe.md').exists()
    assert (step / 'candidate.patch').is_file()

    git(project, 'update-ref', ref, data['base'])
    choose(topic, 'invalid')
    assert cli(project, 'step')['completed_rounds'] == 2
    assert (topic / 'reviews').read_text() == 'review\n'
    assert json.loads((step / 'decision.json').read_text())['verdict'] == {
        'decision': 'reject', 'reason': 'correctness regression despite speedup'}
    assert (step / 'result.md').read_text() == 'Observed 90 cycles vs baseline 100 cycles. Golden failed: golden.txt\n'
    assert (step / 'golden.txt').read_text() == 'actual=7 expected=6\n'
    assert git(project, 'rev-parse', ref) == record(steps / 'step-02')['base'] == data['base']
    assert (steps / 'step-02/result.md').read_text() == 'original'


@pytest.mark.parametrize('boundary', ['before-decision.json', 'after-decision.json'])
def test_resolved_git_decision_is_recovered_before_dispatch(project, boundary):
    topic = setup(project, 2)
    cli(project, 'step')
    cli(project, 'step')
    steps = topic / 'steps'
    step = steps / 'step-01'
    ref = json.loads((topic / '.git-worktrees').read_text())['ref']
    crash_step(project, boundary)
    data = record(step)
    assert data['resolved'] and git(project, 'rev-parse', ref) == data['commit']
    assert cli(project, 'status')['publishing']
    git(project, 'update-ref', ref, data['base'])

    assert 'private Git baseline' in cli(project, 'step', ok=False)
    assert cli(project, 'status')['publishing']
    assert 'Evidence reviewed.' not in (topic / 'STATE.md').read_text()
    assert not (steps / 'step-02/probe.md').exists()

    git(project, 'update-ref', ref, data['commit'])
    choose(topic, 'invalid')
    assert cli(project, 'step')['completed_rounds'] == 2
    assert (topic / 'reviews').read_text() == 'review\n'
    assert json.loads((step / 'decision.json').read_text()) == {
        'status': 'IN_PROGRESS',
        'verdict': {'decision': 'accept', 'reason': 'measured effect'},
        'policy_state': {'low_yield_streak': 2},
    }
    assert (topic / 'STATE.md').read_text().count('Evidence reviewed.') == 1
    assert git(project, 'rev-parse', ref) == record(steps / 'step-02')['base'] == data['commit']
    assert (steps / 'step-02/result.md').read_text() == '1'


def test_snapshot_failure_preserves_experiment_for_recovery(project):
    topic = setup(project, 1)
    cli(project, 'step')
    (topic / 'lock-index').touch()
    assert 'index.lock' in cli(project, 'step', ok=False)

    step = topic / 'steps/step-01'
    data = record(step)
    wt = project / '.archa/worktrees' / data['id']
    lock = Path(git(wt, 'rev-parse', '--absolute-git-dir')) / 'index.lock'
    status = cli(project, 'status')
    assert status['publishing'] and status['completed_rounds'] == 0
    assert 'index.lock' in status['error']
    assert not (step / 'outcome.json').exists() and not (step / 'result.md').exists()
    assert (wt / 'source').read_text() == '1'

    path = project / '.archa/workers.json'
    config = json.loads(path.read_text())
    config['executor']['command'] = [sys.executable, '-c', 'raise RuntimeError("experiment reran")']
    path.write_text(json.dumps(config))
    lock.unlink()
    status = cli(project, 'step')
    assert status['completed_rounds'] == 1 and status['status'] == 'BUDGET_EXHAUSTED'
    assert not status['publishing']
    assert record(step)['id'] == data['id'] and record(step)['resolved']
    assert json.loads((step / 'outcome.json').read_text()) == {'kind': 'candidate'}
    assert (step / 'result.md').read_text() == 'original'
    assert 'GIT binary patch' in (step / 'candidate.patch').read_text()


@pytest.mark.parametrize('boundary', ['after-commit', 'after-outcome.json'])
def test_prepared_result_requires_its_original_git_candidate_record(project, boundary):
    topic = setup(project, 1)
    cli(project, 'step')
    crash_step(project, boundary)
    step = topic / 'steps/step-01'
    path = step / 'candidate.json'
    candidate = path.read_bytes()
    path.unlink()

    assert 'candidate.json' in cli(project, 'step', ok=False)
    assert not path.exists()
    status = cli(project, 'status')
    assert status['publishing'] and status['completed_rounds'] == 0

    path.write_bytes(candidate)
    assert cli(project, 'step')['status'] == 'BUDGET_EXHAUSTED'
    assert record(step)['id'] == json.loads(candidate)['id']
    assert (step / 'result.md').read_text() == 'original'


@pytest.mark.parametrize('boundary', ['after-commit', 'after-outcome.json'])
def test_prepared_result_waits_for_its_confirmed_git_baseline(project, boundary):
    topic = setup(project, 1)
    ref = json.loads((topic / '.git-worktrees').read_text())['ref']
    cli(project, 'step')
    crash_step(project, boundary)
    step = topic / 'steps/step-01'
    candidate = record(step)
    other = git(project, '-c', 'user.name=test', '-c', 'user.email=test@example.org',
                'commit-tree', 'HEAD^{tree}', '-p', 'HEAD', '-m', 'different baseline')
    git(project, 'update-ref', ref, other)

    assert 'private Git baseline' in cli(project, 'step', ok=False)
    status = cli(project, 'status')
    assert status['publishing'] and status['completed_rounds'] == 0

    git(project, 'update-ref', ref, candidate['base'])
    assert cli(project, 'step')['status'] == 'BUDGET_EXHAUSTED'
    assert record(step)['id'] == candidate['id']
    assert (step / 'result.md').read_text() == 'original'


def test_next_executor_refuses_private_ref_drift_after_formal_accept(project):
    topic = setup(project, 2)
    for _ in range(3):
        cli(project, 'step')
    accepted = record(topic / 'steps/step-01')
    ref = json.loads((topic / '.git-worktrees').read_text())['ref']
    assert cli(project, 'status')['baseline_ref'] == accepted['commit']
    git(project, 'update-ref', ref, accepted['base'])

    assert 'private Git baseline' in cli(project, 'step', ok=False)
    step = topic / 'steps/step-02'
    assert not (step / 'result.md').exists()
    assert not (step / 'candidate.json').exists()


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX executable fixture')
def test_worktree_ignores_host_hooks_passes_topic_add_dir_and_diff_stat(project, monkeypatch):
    import os
    from opc.tests.worker_fixture import attempt_file

    git(project, 'init', '-q')
    (project / 'source').write_text('original\n')
    git(project, 'add', 'source')
    git(project, '-c', 'user.name=test', '-c', 'user.email=test@example.org', 'commit', '-qm', 'initial')
    hook = project / '.git/hooks/post-checkout'
    hook.write_text('#!/bin/sh\necho host-hook-failed >&2\nexit 99\n')
    hook.chmod(0o755)

    cli(project, 'init', '--git-worktrees', '--goal', 'Verify worktree bounds', '--max-rounds', '2')
    topic = project / '.archa/topics/research'
    binary = project / 'bin/codex'
    binary.parent.mkdir(exist_ok=True)
    binary.write_text('#!' + sys.executable + '\n' + f'''import json, pathlib, re, sys
topic = pathlib.Path({str(topic)!r})
prompt = sys.stdin.read()
if prompt.startswith('Role: expert'):
    state = pathlib.Path(re.search(r'Write the cognitive body to (.+?)\\. ArcHa', prompt)[1])
    probe = pathlib.Path(re.search(r'write one probe to (.+)\\.', prompt)[1])
    decision = {{'status': 'IN_PROGRESS'}}
    if 'Review the retained candidate' in prompt:
        assert '<candidate_diff_stat>' in prompt and 'source' in prompt
        decision['verdict'] = {{'decision': 'accept', 'reason': 'diff stat verified'}}
    state.write_text('Reviewed.')
    state.with_name('decision.json').write_text(json.dumps(decision))
    probe.write_text('WORKSPACE: git-worktree\\nEdit source')
else:
    assert '--add-dir' in sys.argv
    assert sys.argv[sys.argv.index('--add-dir') + 1] == str(topic)
    (pathlib.Path.cwd() / 'source').write_text('updated\\nline2\\n')
    output = pathlib.Path(re.search(r'Write the result to (.+?)\\. Write ', prompt)[1])
    output.write_text('## Handoff\\nUpdated source.\\n')
    output.with_name('outcome.json').write_text(json.dumps({{'kind': 'candidate'}}))
''')
    binary.chmod(0o755)
    monkeypatch.setenv('PATH', str(binary.parent) + os.pathsep + os.environ['PATH'])
    (project / '.archa/workers.json').write_text(json.dumps({
        'expert': {'provider': 'codex'},
        'executor': {'provider': 'codex'},
    }))

    assert cli(project, 'step')['next_action'] == 'executor'
    assert cli(project, 'step')['completed_rounds'] == 1
    assert cli(project, 'step')['reviewed_rounds'] == 1
    review_prompt = attempt_file(topic / 'steps/step-02', 'expert', 'prompt.md').read_text()
    assert '<candidate_diff_stat>' in review_prompt and 'source' in review_prompt
