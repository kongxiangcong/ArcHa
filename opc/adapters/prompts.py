"""Stateless role context, with historical evidence available on demand."""
import json

from ..core import candidates
from ..core.workspace import review_round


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
    review = review_round(directory, finalize=role == 'expert_finalize',
                          revise=role == 'expert_revise') if expert else None
    retention = ("Follow the goal's candidate retention rules. By default, keep effective changes "
                 "and revert only your own ineffective changes.")
    git_mode = (topic / '.git-worktrees').exists()
    if git_mode:
        if expert:
            if role != 'expert_finalize':
                parts.append('Start each new or revised probe with exactly WORKSPACE: git-worktree '
                             'for source edits or WORKSPACE: read-only for investigation.')
            if review and (review / 'candidate.json').exists():
                record = json.loads((review / 'candidate.json').read_text())
                tree = workspace.control / 'worktrees' / record['id']
                parts.append(f'Review the retained candidate at {tree} (read only), commit {record["commit"]}, '
                             f'base {record["base"]}, patch {review / "candidate.patch"} and result. '
                             'In decision.json include a verdict object with decision ("accept" or "reject") '
                             'and a nonempty reason.')
        elif candidates.mode(directory / 'probe.md'):
            retention = (
                'Edit only the current detached worktree. Leave the tested source intact for Expert review. '
                f'Keep evidence outside the worktree in {directory}. ArcHa snapshots Git-trackable files, '
                'including new files. Explicitly stage any required ignored source.')
        else:
            parts.append('Read-only probe: leave project source intact.')
    elif expert and review:
        outcome = json.loads((review / 'outcome.json').read_text(encoding='utf-8'))
        if outcome['kind'] == 'candidate':
            parts.append(f'Review the experiment against baseline {outcome["baseline_ref"]} and tested '
                         f'candidate {outcome["candidate_ref"]}. Resolve local references relative to {topic}. '
                         'In decision.json include a verdict object with decision ("accept" or "reject") '
                         'and a nonempty reason.')
    elif not expert:
        baseline = workspace.executor_baseline(directory)
        if baseline is None:
            parts.append("Use the initial baseline specified in the topic's goal and environment entry.")
        else:
            parts.append(f'Current baseline: {baseline}')
    if expert:
        parts.append(f'Write the cognitive body to {state_file}. ArcHa writes the heading, STATUS and MAX_ROUNDS. '
                     f'Write {state_file.parent / "decision.json"} as a JSON object with status. '
                     'Include verdict only when reviewing a candidate. Include policy_state only when the goal calls for a policy snapshot.')
    else:
        delivery = f'Write the result to {output_file}. Write {output_file.parent / "outcome.json"} as a JSON object'
        if git_mode:
            kind = 'candidate' if (directory / 'candidate.json').exists() else 'diagnostic'
            parts.append(f'{delivery} with kind "{kind}". Keep supporting evidence in {directory}.')
        else:
            parts.append(f'{delivery} with kind "diagnostic" or "candidate". A candidate requires '
                         'distinct baseline_ref and candidate_ref for the preserved baseline and isolated '
                         f'tested artifact. Resolve local references relative to {topic}. If an in-place '
                         'change cannot preserve both, report the limitation as a diagnostic result. '
                         f'Keep supporting evidence in {directory}.')
    parts.extend([
        _section('role_instructions', EXPERT if expert else EXECUTOR.format(retention=retention)),
        _section('goal', (topic / 'GOAL.md').read_text()),
        _section('state', (topic / 'STATE.md').read_text()),
    ])
    if not expert:
        parts.append(_section('probe', (directory / 'probe.md').read_text()))
    else:
        if role == 'expert_finalize':
            directive = ('Digest the final result and record the reasoning in the cognitive body. '
                         'Set status to COMPLETED if the goal is met or BUDGET_EXHAUSTED with remaining gaps. '
                         'Finalization needs no new probe.')
        else:
            if role == 'expert_revise':
                directive = ('Revise the pending probe using the user direction. Do not execute it. '
                             f'Keep IN_PROGRESS and write one probe to {output_file}.')
            else:
                directive = ('For COMPLETED or BLOCKED the cognitive body and decision are sufficient. '
                             f'If continuing, set status to IN_PROGRESS and write one probe to {output_file}.')
        parts.append(_section('turn_directive', directive))
        if role == 'expert_revise':
            parts.append(_section('current_probe', (directory / 'probe.md').read_text()))
            parts.append(_section('user_direction', (directory / 'feedback.md').read_text()))
        if review:
            for kind in ('probe', 'result'):
                parts.append(_section(f'previous_{kind}', (review / f'{kind}.md').read_text()))
    return '\n'.join(parts) + '\n'
