"""Stateless role context, with historical evidence available on demand."""
import json
from pathlib import Path
import re

from ..core import candidates

SHARED_CONTEXT_LIMIT = 16 * 1024
HANDOFF_WARN_BYTES = 16 * 1024
MAX_READ_ANCHORS = 8
MAX_READ_BYTES = 32 * 1024
READ_LINE = re.compile(r'^READ:[ \t]+(.+?)[ \t]*$')
LINE_RANGE = re.compile(r'^(.*?):([1-9][0-9]*)-([1-9][0-9]*)$')

EXPERT = """- Keep STATE current: baseline, facts and evidence paths, confirmed codebase/artifact anchors (key files and line ranges), explanations, hypotheses, closed branches and open questions. Absorb each result once. Replace superseded findings and cite the source round. Keep goal rules and past operations in their original files.
- Update the mechanism model as evidence arrives. Choose one question based on goal benefit, information value, cost and remaining rounds. For performance, distinguish local gains from end-to-end benefit on the critical path.
- Give the probe's question, hypothesis and supporting evidence or rationale. State its scope and why the answer matters. Use the simplest sufficient method, list actions separately and say when to stop if later work depends on a finding. When key files or line ranges are known, optionally add `READ: relative/path[:start-end]` lines in the probe so Executor avoids rescanning.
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


def _shared_context(topic):
    path = topic / 'CONTEXT.md'
    if not path.is_file() or path.is_symlink():
        return None
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if not raw.strip():
        return None
    if len(raw) > SHARED_CONTEXT_LIMIT:
        return f'Shared context (exceeds {SHARED_CONTEXT_LIMIT} bytes inline limit; read as needed): {path}'
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        return f'Shared context (non-UTF-8; inspect as needed): {path}'
    return _section('shared_context', text)


def _iter_read_specs(probe_text):
    fence = ''
    seen = set()
    specs = []
    for raw in probe_text.splitlines():
        fence_match = re.match(r'^ {0,3}(`{3,}|~{3,})([^\n]*)$', raw)
        if fence:
            if fence_match and fence_match.group(1).startswith(fence) and not fence_match.group(2).strip():
                fence = ''
            continue
        if fence_match:
            marks, rest = fence_match.groups()
            if marks[0] != '`' or '`' not in rest:
                fence = marks
            continue
        match = READ_LINE.match(raw)
        if not match:
            continue
        spec = match.group(1).strip()
        if spec and spec not in seen:
            seen.add(spec)
            specs.append(spec)
    return specs


def _resolve_read_target(rel_path, roots):
    if not rel_path or '\x00' in rel_path:
        return None, 'invalid path'
    candidate = Path(rel_path)
    if candidate.is_absolute() or '..' in candidate.parts:
        return None, 'must be a relative path inside project or topic'
    for root in roots:
        base = root.resolve()
        target = base / candidate
        try:
            resolved = target.resolve(strict=True)
        except OSError:
            continue
        if not resolved.is_relative_to(base):
            return None, 'path escapes workspace'
        if not resolved.is_file():
            return None, 'not a regular file'
        return resolved, None
    return None, 'file not found'


def extract_read_context(probe_text, workdir, topic):
    """Resolve optional `READ: path[:start-end]` lines from probe.md into bounded inline slices."""
    specs = _iter_read_specs(probe_text)
    if not specs:
        return None
    roots = (workdir, topic)
    chunks = []
    used = 0
    for index, spec in enumerate(specs):
        if index >= MAX_READ_ANCHORS:
            remaining = len(specs) - MAX_READ_ANCHORS
            chunks.append(f'--- {remaining} additional READ anchor(s) omitted (read on demand) ---')
            break
        start = end = None
        rel_path = spec
        range_match = LINE_RANGE.match(spec)
        if range_match:
            rel_path, s_text, e_text = range_match.groups()
            start, end = int(s_text), int(e_text)
            if start > end:
                chunks.append(f'--- {spec} (read on demand: invalid line range) ---')
                continue
        resolved, error = _resolve_read_target(rel_path, roots)
        if error:
            chunks.append(f'--- {spec} (read on demand: {error}) ---')
            continue
        try:
            raw = resolved.read_bytes()
        except OSError:
            chunks.append(f'--- {spec} (read on demand: unreadable) ---')
            continue
        if b'\x00' in raw:
            chunks.append(f'--- {spec} (read on demand: binary file) ---')
            continue
        try:
            text = raw.decode('utf-8')
        except UnicodeDecodeError:
            chunks.append(f'--- {spec} (read on demand: non-UTF-8 file) ---')
            continue
        if start is not None:
            lines = text.splitlines()
            snippet = '\n'.join(lines[start - 1:end])
        else:
            snippet = text
        block = f'--- {spec} ---\n{snippet.rstrip()}'
        size = len(block.encode('utf-8'))
        if used + size > MAX_READ_BYTES:
            chunks.append(f'--- {spec} (read on demand: exceeds {MAX_READ_BYTES} bytes inline read budget) ---')
            continue
        used += size
        chunks.append(block)
    return _section('read_context', '\n\n'.join(chunks)) if chunks else None


def prompt(workspace, role, directory, state_file, output_file, *, status, review, candidate, baseline):
    topic = workspace.path
    expert = role.startswith('expert')
    git_mode = (topic / '.git-worktrees').exists()
    retention = ("Follow the goal's candidate retention rules. By default, keep effective changes "
                 "and revert only your own ineffective changes.")
    if git_mode and not expert and candidate is not None:
        retention = ('Edit only the current detached worktree. Leave the tested source intact for Expert review. '
                     'ArcHa snapshots Git-trackable files, '
                     'including new files. Explicitly stage any required ignored source.')

    # 1. Static prefix (ordered first for prompt-cache stability across rounds).
    parts = [f'Role: {role}', f'History (read only as needed): {topic / "steps"}']
    runbook = topic / 'RUNBOOK.md'
    if runbook.is_file():
        parts.append(f'Reference runbook (read only as needed): {runbook}')
    if git_mode and expert and role != 'expert_finalize':
        parts.append('Start each new or revised probe with exactly WORKSPACE: git-worktree '
                     'for source edits or WORKSPACE: read-only for investigation.')
    parts.extend([
        _section('role_instructions', EXPERT if expert else EXECUTOR.format(retention=retention)),
        _section('goal', (topic / 'GOAL.md').read_text(encoding='utf-8')),
    ])
    shared = _shared_context(topic)
    if shared:
        parts.append(shared)

    # 2. Semi-static evolving cognition.
    parts.append(_section('state', (topic / 'STATE.md').read_text(encoding='utf-8')))

    # 3. Per-round dynamic directives, delivery paths, and round payload.
    if expert:
        parts.append(f'Remaining rounds: {status["max_rounds"] - status["completed_rounds"]}')
        parts.append(f'Write the cognitive body to {state_file}. ArcHa writes the heading, STATUS and MAX_ROUNDS. '
                     f'Write {state_file.parent / "decision.json"} as a JSON object with status. '
                     'Include policy_state only for a review whose goal calls for a snapshot.')
        if not review:
            parts.append('Do not include verdict when there is no result under review.')
    else:
        if git_mode:
            if candidate is None:
                parts.append('Read-only probe: inspect baseline source at this commit and leave project source intact.')
            parts.append(f'Current baseline: {baseline}')
        elif baseline is None:
            parts.append("Use the initial baseline specified in the topic's goal and environment entry.")
        else:
            parts.append(f'Current baseline: {baseline}')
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
    if not expert:
        parts.append("Use GOAL's Environment entry for setup and execution.")
        if status['completed_rounds'] == 0:
            parts.append('If the Environment entry or runbook specifies a short readiness check without a recorded receipt, '
                         'run it within the goal scope and record the command and outcome in the result.')
        probe_text = (directory / 'probe.md').read_text(encoding='utf-8')
        parts.append(_section('probe', probe_text))
        read_context = extract_read_context(probe_text, candidate.tree if candidate else workspace.project, topic)
        if read_context:
            parts.append(read_context)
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
            parts.append(_section('current_probe', (directory / 'probe.md').read_text(encoding='utf-8')))
            parts.append(_section('user_direction', (directory / 'feedback.md').read_text(encoding='utf-8')))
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
            stat = candidates.diff_stat(workspace.project, record['base'], record['commit'])
            if stat:
                parts.append(_section('candidate_diff_stat', stat))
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
        if len(status['handoff'].encode('utf-8')) > HANDOFF_WARN_BYTES:
            parts.append('Note: Handoff exceeded 16 KiB; keep future handoffs concise and link long detail by path.')
        parts.append('If the evidence or its scope is unclear, read the original probe and result and check '
                     'the cited evidence before deciding.')
    else:
        parts.append('Handoff missing from the first content section. Review the full result and probe below.')
        parts.append(_section('previous_probe', probe_path.read_text(encoding='utf-8')))
        parts.append(_section('previous_result', result_path.read_text(encoding='utf-8')))
    return parts
