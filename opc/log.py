"""On-demand, offline reading report from authoritative topic materials."""
import json
from pathlib import Path
import re
from .core.attempts import topic_usage
from .core.workspace import TopicWorkspace


def excerpt_text(text):
    lines = text.splitlines()
    prose = ' '.join(line.strip() for line in lines if line.strip() and
                     not line.startswith(('#', 'STATUS:', 'MAX_ROUNDS:')))
    # Bounded quotations keep the report a reading guide, not a second state file.
    # Links in quoted excerpts remain in their original document's context.
    prose = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', prose)
    return '> ' + (prose[:600] + '…' if len(prose) > 600 else prose)


def excerpt(path):
    return excerpt_text(path.read_text(encoding='utf-8'))


def understanding(path):
    # Preserve each cognitive category, including later unresolved questions.
    sections = re.split(r'(?m)^## ', path.read_text(encoding='utf-8'))
    if len(sections) == 1:
        return excerpt_text(sections[0])
    return '\n\n'.join('### ' + section.split('\n', 1)[0] + '\n\n' +
                        excerpt_text(section.partition('\n')[2]) for section in sections[1:])


def round_progress(status, usage=None):
    reviewed = status['reviewed_rounds']
    pending = status['pending_verdict']
    pending_text = {True: 'yes', False: 'no', None: 'unknown'}[pending]
    verdict = status['verdict']
    lines = [f"- **Executed rounds** {status['completed_rounds']} / {status['max_rounds']}",
             f"- **Reviewed rounds** {reviewed if reviewed is not None else 'unknown'}",
             f'- **Pending candidate verdict** {pending_text}',
             f"- **Formal baseline** {status['baseline_ref'] or 'unknown'}"]
    if 'policy_state' in status:
        lines.append('- **Policy snapshot** ' + json.dumps(status['policy_state'], ensure_ascii=False))
    if usage is not None:
        inp = usage['input_tokens']
        cached = usage['cached_input_tokens']
        rate = f' ({cached / inp * 100:.1f}% cached)' if inp else ''
        lines.append(f"- **Recorded token usage** input {inp:,}{rate}, output {usage['output_tokens']:,} "
                     f"across {usage['calls']} calls ({usage['repairs']} repairs)")
    if status['completed_rounds']:
        if status['handoff'] is None:
            lines.append('- **Latest Handoff** unknown')
        if verdict:
            lines.append(f"- **Latest verdict** {verdict['decision']}")
        elif pending is None:
            lines.append('- **Latest verdict** unknown')
    parts = ['\n'.join(lines)]
    if status['handoff'] is not None:
        parts.append(status['handoff'])
    if verdict:
        parts.append('## Latest verdict reason\n\n' + verdict['reason'])
    return parts


def generate_report(project: Path, topic: str) -> Path:
    workspace = TopicWorkspace(project, topic)
    with workspace.writer():
        status = workspace.status()
        if status['publishing']:
            raise ValueError('topic publication is pending; resume before generating a report')
        parts = [f'# Research progress: {topic}',
                 'Derived reading report. GOAL.md, STATE.md and committed rounds remain authoritative. '
                 'The current understanding below is not a historical state snapshot.',
                 f"The topic is **{status['status']}**. Next action is {status['next_action']}."]
        if status['status'] == 'COMPLETED':
            parts.append('The research objective was achieved.')
        parts.extend(round_progress(status, topic_usage(workspace.path)))
        parts.extend(['## Research objective\n\n[Source: GOAL.md](GOAL.md)\n\n' +
                      excerpt(workspace.path / 'GOAL.md'),
                      '## Current understanding and remaining questions\n\n[Source: STATE.md](STATE.md)\n\n' +
                      understanding(workspace.path / 'STATE.md')])
        for number, complete in workspace.rounds():
            relative = f'steps/step-{number:02d}'
            parts.append(f'## Round {number}: ' + ('observed evidence' if complete else 'pending investigation'))
            for name in ('probe.md', 'result.md') if complete else ('probe.md',):
                path = workspace.path / relative / name
                parts.append(f'[{name}]({relative}/{name})\n\n' + excerpt(path))
        parts.append('## Interpretation\n\nRead the observations above against the current understanding and '
                     'its stated conditions. Pending probes have no result yet. Original materials and scripts '
                     'remain at their cited locations; this report does not establish additional findings.')
        output = workspace.path / 'PROGRESS_LOG.md'
        if output.is_symlink():
            raise ValueError('report path must not be redirected')
        output.write_text('\n\n'.join(parts) + '\n', encoding='utf-8')
        return output
