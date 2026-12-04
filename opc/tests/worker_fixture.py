"""Deterministic file-protocol CLI used only by tests."""
import json
from pathlib import Path
import sys


def custom():
    return {'provider': 'custom', 'command': [sys.executable, str(Path(__file__).resolve()),
            '{topic_dir}', '{state_file}', '{output_file}']}


def attempt_file(step, role, name):
    return sorted((step / '.attempts').glob(f'*-{role}'))[-1] / name


if __name__ == '__main__':
    topic, state, output = map(Path, sys.argv[1:])
    prompt = sys.stdin.read()
    role = prompt.splitlines()[0].removeprefix('Role: ')
    if role.startswith('expert'):
        body = (topic / 'STATE.md').read_text().partition('\n\n')[2]
        state.write_text(body + '\nPrepared one focused evidence question.\n')
        (state.parent / 'decision.json').write_text(json.dumps({'status': 'IN_PROGRESS'}))
        if role != 'expert_finalize':
            output.write_text('# Probe\n\nCheck the supplied evidence for:\n' + (topic / 'GOAL.md').read_text())
    else:
        output.write_text('# Result\n\nObserved the current probe:\n' + (output.parent.parent / 'probe.md').read_text())
        (output.parent / 'outcome.json').write_text(json.dumps({'kind': 'diagnostic'}))
    print('Deterministic ' + role + ' completed.')
