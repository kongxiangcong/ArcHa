"""Git-backed candidates. All transitions run under the project writer lock."""
import json
import os
from pathlib import Path
import subprocess
import uuid


def git(cwd, *args, stdout=subprocess.PIPE):
    env = {**os.environ, 'LC_ALL': 'C'}
    result = subprocess.run(['git', '-c', 'core.hooksPath=/dev/null', '-C', str(cwd), *args],
                            stdout=stdout, stderr=subprocess.PIPE, env=env)
    if result.returncode:
        detail = os.fsdecode(result.stderr).strip() or f'exited with status {result.returncode}'
        raise ValueError(f'{cwd}: git {" ".join(args)}: {detail}')
    return os.fsdecode(result.stdout).strip() if result.stdout is not None else None


def diff_stat(project, base, commit):
    return git(project, 'diff', '--stat', '--no-ext-diff', '--no-textconv', '--no-color',
               '--submodule=short', base, commit, '--')


def save(path, data):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
    tmp.replace(path)


def enable(w):
    path = w.path / '.git-worktrees'
    if Path(git(w.project, 'rev-parse', '--show-toplevel')).resolve() != w.project:
        raise ValueError('git-worktrees requires a Git project root')
    if not path.exists():
        ref = 'refs/archa/' + uuid.uuid4().hex + '/baseline'
        base = git(w.project, 'rev-parse', 'HEAD')
        git(w.project, 'update-ref', ref, base, '')
        save(path, {'ref': ref, 'base': base})


def mode(probe):
    header = probe.read_text(encoding='utf-8').splitlines()[:1]
    if header == ['WORKSPACE: git-worktree']:
        return True
    if header == ['WORKSPACE: read-only']:
        return False
    raise ValueError(f'{probe}: expected WORKSPACE: git-worktree or WORKSPACE: read-only on first line')


def check_baseline(project, context, ref, allowed):
    current = git(project, 'rev-parse', '--verify', ref)
    if allowed and current not in allowed:
        raise ValueError(f'{context}: private Git baseline {ref} is {current}; '
                         f'expected {" or ".join(allowed)}')
    return current


class Candidate:
    def __init__(self, w, directory, *, base=None):
        self.project = w.project
        self.directory = directory
        self.record = directory / 'candidate.json'
        self.ref = json.loads((w.path / '.git-worktrees').read_text())['ref']
        if base is not None and not self.record.exists():
            self.data = dict(id=uuid.uuid4().hex, base=base)
            save(self.record, self.data)
        else:
            self.data = json.loads(self.record.read_text())
        if base is not None and self.data['base'] != base:
            raise ValueError(f'{self.record}: candidate base {self.data["base"]} differs from confirmed Git baseline {base}')
        self.tree = w.control / 'worktrees' / self.data['id']
        if self.tree.resolve() != self.tree or self.tree.parent != w.control / 'worktrees':
            raise ValueError(f'invalid candidate path: {self.tree}')
        common = git(w.project, 'rev-parse', '--path-format=absolute', '--git-common-dir')
        self.admin = Path(common) / 'worktrees' / self.tree.name
        self.owner = self.admin / 'archa-round'

    def verify(self):
        backlink = self.admin / (self.admin / 'gitdir').read_text().strip()
        if backlink.resolve() != self.tree / '.git':
            raise ValueError(f'candidate registration points elsewhere: {backlink}')
        if self.tree.exists() and (Path(git(self.tree, 'rev-parse', '--absolute-git-dir')) != self.admin
                                   or git(self.tree, 'rev-parse', '--abbrev-ref', 'HEAD') != 'HEAD'):
            raise ValueError(f'expected owned detached worktree: {self.tree}')
        if self.data.get('ready') and (not self.owner.is_file()
                                       or self.owner.read_text(encoding='utf-8') != str(self.directory)):
            raise ValueError(f'worktree no longer belongs to {self.directory}: {self.tree}')

    def prepare(self):
        if not self.tree.exists() and not self.admin.exists() and not self.data.get('ready'):
            self.tree.parent.mkdir(parents=True, exist_ok=True)
            git(self.project, 'worktree', 'add', '--detach', str(self.tree), self.data['base'])
        if not self.tree.is_dir():
            raise ValueError(f'candidate worktree is missing: {self.tree}')
        self.verify()
        if not self.data.get('ready'):
            if git(self.tree, 'rev-parse', 'HEAD') != self.data['base']:
                raise ValueError(f'new candidate does not match its baseline: {self.tree}')
            self.owner.write_text(str(self.directory), encoding='utf-8')
            self.data['ready'] = True
            save(self.record, self.data)

    def check_baseline(self, *allowed):
        return check_baseline(self.project, self.directory, self.ref, allowed)

    def require_unchanged(self):
        if not self.data.get('ready'):
            raise ValueError(f'expected owned detached worktree: {self.tree}')
        self.verify()
        if (git(self.tree, 'rev-parse', 'HEAD') != self.data['base']
                or git(self.tree, 'status', '--porcelain', '--ignore-submodules=none')):
            raise ValueError(f'{self.directory}: an unresolved Git candidate with changes cannot be published as diagnostic')

    def discard_unchanged(self):
        self.check_baseline(self.data['base'])
        if self.data.get('resolved'):
            return
        if self.tree.exists() or self.admin.exists():
            self.require_unchanged()
            git(self.project, 'worktree', 'remove', str(self.tree))
        self.data['resolved'] = True
        save(self.record, self.data)

    def snapshot(self):
        self.verify()
        if 'commit' not in self.data:
            git(self.tree, 'add', '-A')
            tree = git(self.tree, 'write-tree')
            head = git(self.tree, 'rev-parse', 'HEAD')
            git(self.tree, 'merge-base', '--is-ancestor', self.data['base'], head)
            if tree != git(self.tree, 'rev-parse', 'HEAD^{tree}'):
                commit = git(self.tree, '-c', 'user.name=ArcHa', '-c', 'user.email=archa@localhost',
                             'commit-tree', tree, '-p', head, '-m', self.directory.name)
                git(self.tree, 'update-ref', '--no-deref', 'HEAD', commit, head)
                head = commit
            if git(self.tree, 'status', '--porcelain', '--ignore-submodules=none'):
                raise ValueError(f'candidate contains changes outside its Git snapshot: {self.tree}')
            self.data['commit'] = head
            save(self.record, self.data)
        elif git(self.tree, 'rev-parse', 'HEAD') != self.data['commit']:
            raise ValueError(f'candidate HEAD changed after snapshot: {self.tree}')
        with (self.directory / 'candidate.patch').open('wb') as patch:
            git(self.tree, 'diff', '--binary', '--full-index', '--no-ext-diff', '--no-textconv',
                '--no-color', '--submodule=short',
                '--src-prefix=a/', '--dst-prefix=b/', self.data['base'], self.data['commit'], '--', stdout=patch)

    def require_snapshot(self):
        self.verify()
        patch = self.directory / 'candidate.patch'
        if not self.data.get('commit') or not patch.is_file():
            raise ValueError(f'{self.directory}: prepared result requires its original Git candidate commit and {patch.name}')
        if git(self.tree, 'rev-parse', 'HEAD') != self.data['commit']:
            raise ValueError(f'candidate HEAD changed after snapshot: {self.tree}')

    def apply(self, decision):
        base, commit = self.data['base'], self.data['commit']
        resolved = self.data.get('resolved')
        expected = commit if decision == 'accept' else base
        allowed = (base, commit) if decision == 'accept' and not resolved else (expected,)
        current = self.check_baseline(*allowed)
        if resolved:
            return
        registered = self.tree.exists() or self.admin.exists()
        if registered:
            self.verify()
            if self.tree.exists() and git(self.tree, 'rev-parse', 'HEAD') != commit:
                raise ValueError(f'candidate HEAD changed after snapshot: {self.tree}')
        if current != expected:
            git(self.project, 'update-ref', '--no-deref', self.ref, expected, base)
        if registered:
            git(self.project, 'worktree', 'remove', str(self.tree))
        self.data['resolved'] = True
        save(self.record, self.data)
