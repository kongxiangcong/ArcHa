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

    def record_exit(self, status, code, error):
        data = self.read()
        data['worker'] = dict(status=status, exit_code=code, **({'error': error} if error else {}))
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
