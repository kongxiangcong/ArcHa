"""Stateless role context, with historical evidence available on demand."""
import json


EXPERT = """- Keep STATE current: baseline, facts and evidence paths, explanations, hypotheses, closed branches and open questions. Absorb each result once. Replace superseded findings and cite the source round. Keep goal rules and past operations in their original files.
- Update the mechanism model as evidence arrives. Choose one question based on goal benefit, information value, cost and remaining rounds. For performance, distinguish local gains from end-to-end benefit on the critical path.
- Give the probe's question, hypothesis and supporting evidence or rationale. State its scope and why the answer matters. Use the simplest sufficient method, list actions separately and say when to stop if later work depends on a finding.
- Specify evidence and checks due this round. For authorized interventions, verify effect, correctness and goal benefit. Account for tests required by the goal before declaring completion.
- Close branches with scoped reasons and reopen conditions. Change assumptions only within GOAL's authorization. Before BLOCKED, explain missing conditions and why no alternative remains. COMPLETED requires meeting the goal and does not authorize merge or publication.
- Review existing evidence and specify any next experiment in the probe. Do not run the next experiment. Execution belongs to the Executor.
- Preserve the goal, budget and completed rounds."""

EXECUTOR = """- Execute the current probe within the goal's authorization. Run checks due this round and record outcomes or missing conditions.
- For code or configuration changes, verify the intervention took effect, correctness and benefit against baseline. {retention}
- Open result.md with ## Handoff after any title. Briefly give observations and key checks, what changed in the current understanding, limits and reopen conditions, and evidence paths. Put long tables, commands and traces in the supporting detail.
- Report actions, observations, evidence paths, conclusions and what remains in the workspace. Separate facts from hypotheses. Cite existing evidence and keep new artifacts only as needed for reproduction.
- Leave the goal, state, budget and completed rounds intact. Expert decides the next step."""


def _section(tag, body):
    body = body.rstrip('\n')
    return f'<{tag}>\n{body}\n</{tag}>'


def prompt(workspace, role, directory, state_file, output_file, *, status, review, candidate, baseline):
    topic = workspace.path
    expert = role.startswith('expert')
    parts = [f'Role: {role}', f'History (read only as needed): {topic / "steps"}']
    runbook = topic / 'RUNBOOK.md'
    if runbook.is_file():
        parts.append(f'Reference runbook (read only as needed): {runbook}')
    if expert:
        parts.append(f'Remaining rounds: {status["max_rounds"] - status["completed_rounds"]}')
    retention = ("Follow the goal's candidate retention rules. By default, keep effective changes "
                 "and revert only your own ineffective changes.")
    git_mode = (topic / '.git-worktrees').exists()
    if git_mode:
        if expert:
            if role != 'expert_finalize':
                parts.append('Start each new or revised probe with exactly WORKSPACE: git-worktree '
                             'for source edits or WORKSPACE: read-only for investigation.')
        else:
            if candidate is not None:
                retention = ('Edit only the current detached worktree. Leave the tested source intact for Expert review. '
                             f'Keep evidence outside the worktree in {directory}. ArcHa snapshots Git-trackable files, '
                             'including new files. Explicitly stage any required ignored source.')
            else:
                parts.append('Read-only probe: inspect baseline source at this commit and leave project source intact.')
            parts.append(f'Current baseline: {baseline}')
    elif not expert:
        if baseline is None:
            parts.append("Use the initial baseline specified in the topic's goal and environment entry.")
        else:
            parts.append(f'Current baseline: {baseline}')
    if expert:
        parts.append(f'Write the cognitive body to {state_file}. ArcHa writes the heading, STATUS and MAX_ROUNDS. '
                     f'Write {state_file.parent / "decision.json"} as a JSON object with status. '
                     'Include policy_state only for a review whose goal calls for a snapshot.')
        if not review:
            parts.append('Do not include verdict when there is no result under review.')
    else:
        delivery = f'Write the result to {output_file}. Write {output_file.parent / "outcome.json"} as a JSON object'
        if git_mode:
            if candidate is not None:
                parts.append(f'{delivery} with kind "candidate" if the detached worktree retains changes. '
                             'Use kind "diagnostic" only if its HEAD is still at the baseline and the worktree is clean.')
            else:
                parts.append(f'{delivery} with kind "diagnostic".')
        else:
            parts.append(f'{delivery} with kind "diagnostic" or "candidate". A candidate requires '
                         'distinct baseline_ref and candidate_ref for the preserved baseline and isolated '
                         f'tested artifact. Resolve local references relative to {topic}. If an in-place '
                         'change cannot preserve both, report the limitation as a diagnostic result.')
    parts.append(f'Reserve {output_file.parent} for the declared delivery files. '
                 f'Keep raw evidence and other supporting material in the round directory {directory}.')
    parts.extend([
        _section('role_instructions', EXPERT if expert else EXECUTOR.format(retention=retention)),
        _section('goal', (topic / 'GOAL.md').read_text()),
        _section('state', (topic / 'STATE.md').read_text()),
    ])
    if not expert:
        parts.append("Use GOAL's Environment entry for setup and execution.")
        if status['completed_rounds'] == 0:
            parts.append('If the Environment entry or runbook specifies a short readiness check without a recorded receipt, '
                         'run it within the goal scope and record the command and outcome in the result.')
        parts.append(_section('probe', (directory / 'probe.md').read_text()))
    else:
        if role == 'expert_finalize':
            basis = 'Digest the pending final result' if review else 'Finalize from current cognition'
            directive = (f'{basis} and record the reasoning in the cognitive body. Set status to COMPLETED if the '
                         'goal is met or BUDGET_EXHAUSTED with remaining gaps. '
                         'Finalization needs no new probe.')
        elif role == 'expert_revise':
            directive = ('Revise only the pending probe using the user direction. Carry forward the current cognition '
                         'and settled reviews. Leave execution to the Executor. '
                         f'Keep IN_PROGRESS and write one probe to {output_file}.')
        else:
            directive = ('For COMPLETED or BLOCKED the cognitive body and decision are sufficient. '
                         f'If continuing, set status to IN_PROGRESS and write one probe to {output_file}.')
            if not review:
                directive = 'Plan from the Environment entry in GOAL and the current cognition. ' + directive
        parts.append(_section('turn_directive', directive))
        if role == 'expert_revise':
            parts.append(_section('current_probe', (directory / 'probe.md').read_text()))
            parts.append(_section('user_direction', (directory / 'feedback.md').read_text()))
        if review:
            parts.extend(_review_context(workspace, review, status, git_mode))
    return '\n'.join(parts) + '\n'


def _review_context(workspace, review, status, git_mode):
    probe_path, result_path = review / 'probe.md', review / 'result.md'
    outcome = json.loads((review / 'outcome.json').read_text(encoding='utf-8'))
    parts = [f'Review round {int(review.name[5:])}. Original probe: {probe_path}. Original result: {result_path}.',
             _section('outcome', json.dumps(outcome, ensure_ascii=False))]
    if outcome['kind'] == 'candidate':
        if git_mode:
            record = json.loads((review / 'candidate.json').read_text(encoding='utf-8'))
            tree = workspace.control / 'worktrees' / record['id']
            parts.append(f'Review the retained candidate at {tree} (read only), commit {record["commit"]}, '
                         f'base {record["base"]}, patch {review / "candidate.patch"}.')
        else:
            parts.append(f'Resolve local baseline_ref and candidate_ref relative to {workspace.path}.')
        parts.append('In decision.json include a verdict object with decision ("accept" or "reject") '
                     'and a nonempty reason grounded in the checks and goal criteria.')
    else:
        parts.append('Do not include verdict in decision.json for a diagnostic result.')
    if 'policy_state' in status:
        parts.append(_section('policy_state', json.dumps(status['policy_state'], ensure_ascii=False)))
    if status['handoff'] is not None:
        parts.append(_section('handoff', status['handoff']))
        parts.append('If the evidence or its scope is unclear, read the original probe and result and check '
                     'the cited evidence before deciding.')
    else:
        parts.append('Handoff missing from the first content section. Review the full result and probe below.')
        parts.append(_section('previous_probe', probe_path.read_text(encoding='utf-8')))
        parts.append(_section('previous_result', result_path.read_text(encoding='utf-8')))
    return parts
