"""Stateless role context, with historical evidence available on demand."""
import json

from ..core import candidates


EXPERT = """- Keep STATE current: baseline, facts and evidence paths, explanations, hypotheses, closed branches and open questions. Absorb each result once. Leave goal rules in GOAL and past operations in their round.
- Update the mechanism model as evidence arrives. Choose one question by goal benefit, information value and cost. For performance, distinguish local gains from end-to-end benefit on the critical path.
- Give the probe's question, hypothesis and supporting evidence or rationale. State its scope and why the answer matters. Use the simplest sufficient method, list actions separately and say when to stop if later work depends on a finding.
- Specify evidence and checks due this round. For authorized interventions, verify effect, correctness and goal benefit. Account for tests required by the goal before declaring completion.
- Close branches with reasons and reopen conditions. Before BLOCKED, explain missing conditions and why no alternative remains. COMPLETED requires meeting the goal and does not authorize merge or publication.
- Preserve the goal, budget and completed rounds."""

EXECUTOR = """- Execute the current probe within the goal's authorization. Run checks due this round and record outcomes or missing conditions.
- For code or configuration changes, verify the intervention took effect, correctness and benefit against baseline. {retention}
- Report actions, observations, evidence paths, conclusions and what remains in the workspace. Separate facts from hypotheses. Cite existing evidence and keep new artifacts only as needed for reproduction.
- Leave the goal, state, budget and completed rounds intact. Expert decides the next step."""


def _section(tag, body):
    body = body.rstrip('\n')
    return f'<{tag}>\n{body}\n</{tag}>'


def prompt(workspace, role, directory, state_file, output_file):
    topic = workspace.path
    expert = role.startswith('expert')
    parts = [f'Role: {role}', f'History (read only as needed): {topic / "steps"}']
    runbook = topic / 'RUNBOOK.md'
    if runbook.is_file():
        parts.append(f'Reference runbook (read only as needed): {runbook}')
    review = None
    retention = ("Follow the goal's candidate retention rules. By default, keep effective changes "
                 "and revert only your own ineffective changes.")
    if (topic / '.git-worktrees').exists():
        if expert:
            if role != 'expert_finalize':
                parts.append('Start each new or revised probe with exactly WORKSPACE: git-worktree '
                             'for source edits or WORKSPACE: read-only for investigation.')
            review = candidates.pending_review(directory, finalize=role == 'expert_finalize',
                                                revise=role == 'expert_revise')
            if review:
                record = json.loads((review / 'candidate.json').read_text())
                tree = workspace.control / 'worktrees' / record['id']
                parts.append(f'Review the retained candidate at {tree} (read only), commit {record["commit"]}, '
                             f'base {record["base"]}, patch {review / "candidate.patch"} and result. '
                             f'In addition to normal outputs write {state_file.parent / "verdict.json"} '
                             'as JSON with decision ("accept" or "reject") and a nonempty reason.')
        elif candidates.mode(directory / 'probe.md'):
            retention = (
                'Edit only the current detached worktree. Leave the tested source intact for Expert review. '
                f'Keep evidence outside the worktree in {directory}. ArcHa snapshots Git-trackable files, '
                'including new files. Explicitly stage any required ignored source.')
        else:
            parts.append('Read-only probe: leave project source intact.')
    parts.extend([
        f'Write complete {"state" if expert else "result"} to {state_file if expert else output_file}.',
        _section('role_instructions', EXPERT if expert else EXECUTOR.format(retention=retention)),
        _section('goal', (topic / 'GOAL.md').read_text()),
        _section('state', (topic / 'STATE.md').read_text()),
    ])
    if not expert:
        parts.append(_section('probe', (directory / 'probe.md').read_text()))
    else:
        if role == 'expert_finalize':
            directive = ('Digest the final result. Write state only: COMPLETED if the goal is met, '
                         'otherwise BUDGET_EXHAUSTED with remaining gaps.')
            previous = directory
        else:
            previous = directory.with_name(f'step-{int(directory.name[5:]) - 1:02d}')
            if role == 'expert_revise':
                directive = ('Revise the pending probe using the user direction. Do not execute it. '
                             f'Keep IN_PROGRESS and write one probe to {output_file}.')
            else:
                directive = ('For COMPLETED or BLOCKED write state only. '
                             f'If continuing, mark IN_PROGRESS and write one probe to {output_file}.')
        if review:
            directive = directive.replace('state only', 'state and verdict')
        parts.append(_section('turn_directive', directive))
        if role == 'expert_revise':
            parts.append(_section('current_probe', (directory / 'probe.md').read_text()))
            parts.append(_section('user_direction', (directory / 'feedback.md').read_text()))
        if previous.is_dir():
            for kind in ('probe', 'result'):
                parts.append(_section(f'previous_{kind}', (previous / f'{kind}.md').read_text()))
    return '\n'.join(parts) + '\n'
