"""Local Worker evidence and publication receipts."""
import json
import os
import re
import shutil


ATTEMPT_NAME = re.compile(r'(\d{6,})-(expert|executor|expert_finalize|expert_revise)')
DRAFTS = ('STATE.md', 'probe.md', 'decision.json', 'result.md', 'outcome.json')


def attempt_paths(directory, role=None):
    paths = []
    for path in (directory / '.attempts').glob('*'):
        match = ATTEMPT_NAME.fullmatch(path.name)
        if match and (role is None or match[2] == role):
            paths.append((int(match[1]), path))
    return [path for _, path in sorted(paths)]


class Attempt:
    def __init__(self, path):
        self.path = path
        self.receipt = path / 'receipt.json'

    @classmethod
    def start(cls, directory, role, prompt, *, repair):
        latest = attempt_paths(directory)
        number = int(latest[-1].name.split('-', 1)[0]) + 1 if latest else 1
        path = directory / '.attempts' / f'{number:06d}-{role}'
        path.mkdir(parents=True)
        attempt = cls(path)
        (path / 'prompt.md').write_bytes(prompt.encode('utf-8'))
        (path / 'worker.log').touch()
        attempt.write(dict(repair=repair, worker=dict(status='running', exit_code=None),
                           publication=dict(status='unsubmitted')))
        return attempt

    def read(self):
        return json.loads(self.receipt.read_text(encoding='utf-8'))

    def write(self, data):
        temporary = self.path / '.receipt.tmp'
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n',
                             encoding='utf-8')
        os.replace(temporary, self.receipt)

    def record_exit(self, status, code, error, *, elapsed_seconds=None, usage=None):
        data = self.read()
        data['worker'] = dict(status=status, exit_code=code, **({'error': error} if error else {}))
        if elapsed_seconds is not None:
            data['elapsed_seconds'] = round(elapsed_seconds, 3)
        if usage:
            data['usage'] = dict(usage)
        self.write(data)

    def stage_publication(self, project, targets):
        data = self.read()
        data['publication'] = dict(status='pending', targets=[p.relative_to(project).as_posix() for p in targets])
        self.write(data)

    def publication_failed(self, error):
        data = self.read()
        data['publication']['error'] = str(error)
        self.write(data)

    def published(self, project):
        data = self.read()
        data['publication'] = dict(status='published', materials=[
            path for path in data['publication']['targets'] if (project / path).is_file()
        ])
        self.write(data)

    def preserve_draft(self, stage, error, *, interrupted=False):
        drafts = self.path / 'drafts'
        for name in DRAFTS:
            source = stage / name
            if source.is_file() and not source.is_symlink():
                drafts.mkdir(exist_ok=True)
                shutil.copyfile(source, drafts / name)
        data = self.read()
        if data['worker']['status'] == 'running':
            data['worker']['status'] = 'interrupted'
        data['publication'] = dict(status='interrupted' if interrupted else 'failed', error=str(error))
        self.write(data)


def _read_receipt(path):
    receipt = path / 'receipt.json'
    if not receipt.is_file() or receipt.is_symlink():
        return None
    try:
        data = json.loads(receipt.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _add_usage(totals, usage):
    if not isinstance(usage, dict):
        return False
    inp = usage.get('input_tokens')
    out = usage.get('output_tokens')
    cached = usage.get('cached_input_tokens', 0)
    turns = usage.get('turns', 1)
    if not all(type(v) is int and v >= 0 for v in (inp, out, cached, turns)):
        return False
    totals['input_tokens'] += inp
    totals['cached_input_tokens'] += cached
    totals['output_tokens'] += out
    totals['turns'] += turns
    return True


def round_attempt_summary(directory):
    paths = attempt_paths(directory)
    if not paths:
        return None
    totals = {'input_tokens': 0, 'cached_input_tokens': 0, 'output_tokens': 0, 'turns': 0}
    has_usage = False
    repairs = 0
    elapsed = 0.0
    has_elapsed = False
    roles = {}
    for path in paths:
        role = path.name.split('-', 1)[1]
        data = _read_receipt(path)
        if data is None:
            continue
        if data.get('repair'):
            repairs += 1
        secs = data.get('elapsed_seconds')
        if isinstance(secs, (int, float)) and not isinstance(secs, bool) and secs >= 0:
            elapsed += secs
            has_elapsed = True
        usage = data.get('usage')
        if _add_usage(totals, usage):
            has_usage = True
        entry = roles.setdefault(role, {'calls': 0, 'repairs': 0})
        entry['calls'] += 1
        if data.get('repair'):
            entry['repairs'] += 1
        worker = data.get('worker') if isinstance(data.get('worker'), dict) else {}
        pub = data.get('publication') if isinstance(data.get('publication'), dict) else {}
        if 'status' in worker:
            entry['worker_status'] = worker['status']
        if 'status' in pub:
            entry['publication_status'] = pub['status']
        if isinstance(secs, (int, float)) and not isinstance(secs, bool) and secs >= 0:
            entry['elapsed_seconds'] = round(entry.get('elapsed_seconds', 0.0) + secs, 3)
    if not roles:
        return None
    summary = {'calls': sum(item['calls'] for item in roles.values()), 'repairs': repairs, 'roles': roles}
    if has_elapsed:
        summary['elapsed_seconds'] = round(elapsed, 3)
    if has_usage:
        summary['usage'] = totals
    return summary


def topic_usage(topic_path):
    steps = topic_path / 'steps'
    if not steps.is_dir() or steps.is_symlink():
        return None
    totals = {'input_tokens': 0, 'cached_input_tokens': 0, 'output_tokens': 0, 'turns': 0}
    has_usage = False
    calls = 0
    repairs = 0
    for directory in sorted(steps.glob('step-*')):
        if not directory.is_dir() or directory.is_symlink():
            continue
        for path in attempt_paths(directory):
            data = _read_receipt(path)
            if data is None:
                continue
            calls += 1
            if data.get('repair'):
                repairs += 1
            if _add_usage(totals, data.get('usage')):
                has_usage = True
    if not has_usage:
        return None
    return {**totals, 'calls': calls, 'repairs': repairs}
