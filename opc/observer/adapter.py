"""Read-only projection of authoritative topic documents and runtime logs."""
import codecs
import json
import os
import re
from pathlib import Path

from ..core.attempts import ATTEMPT_NAME, DRAFTS, attempt_paths
from ..core.workspace import RESULT_COMMIT, TopicWorkspace, publication_review


ROLES = ('expert', 'executor', 'expert_finalize', 'expert_revise')
ATTEMPT_MATERIALS = {'prompt.md', 'worker.log', 'worker.events.jsonl', 'receipt.json'}


def attempt_material(parts):
    if (len(parts) < 8 or parts[3] != 'steps' or not re.fullmatch(r'step-\d{2,}', parts[4])
            or parts[5] != '.attempts' or not ATTEMPT_NAME.fullmatch(parts[6])):
        return False
    tail = parts[7:]
    return ((len(tail) == 1 and tail[0] in ATTEMPT_MATERIALS)
            or (len(tail) == 2 and tail[0] == 'drafts' and tail[1] in DRAFTS))


def unpublished_materials(workspace, marker):
    if marker is None:
        return set()
    directory = marker.parent
    if marker.name == RESULT_COMMIT:
        return {directory / name for name in ('outcome.json', 'result.md', 'candidate.json', 'candidate.patch')}
    hidden = {workspace.path / 'STATE.md'}
    if not (directory / 'result.md').exists():
        hidden.add(directory / 'probe.md')
    review = publication_review(marker)
    if review:
        hidden.update({review / 'decision.json', review / 'candidate.json'})
    return hidden


def excerpt(text, title=""):
    body = " ".join(re.sub(r"^\s*#{1,6}\s+", "", line).strip()
                    for line in text.splitlines()
                    if line.strip() and not re.match(r"^(STATUS|MAX_ROUNDS):", line))
    body = " ".join(body.split())
    return dict(title=title[:120] + ("…" if len(title) > 120 else ""),
                title_truncated=len(title) > 120,
                text=body[:240] + ("…" if len(body) > 240 else ""),
                truncated=len(body) > 240, empty=not body)


def reading(path):
    text = path.read_text(encoding="utf-8")
    headings = list(re.finditer(r"^#{1,6} +(.+)$", text, re.M))
    title = headings[0][1] if headings else path.name
    body = text[headings[0].end():] if headings else text
    sections = []
    for index, heading in enumerate(headings):
        if heading[0].startswith("# "):
            continue
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        sections.append(excerpt(text[heading.end():end], heading[1]))
    if path.name == "GOAL.md":
        objective = next((part for part in sections if part['title'].lower() == 'objective'), None)
        if objective is not None:
            return dict(excerpt=objective)
    return dict(excerpt=excerpt(body, title), **(dict(sections=sections) if path.name == 'STATE.md' else {}))


class ObserverError(Exception):
    def __init__(self, status, code, message):
        self.status, self.code, self.message = status, code, message


class ObserverAdapter:
    def __init__(self, root, demo=False, *, topics=None):
        self.root = Path(root).resolve()
        self.demo = demo
        self.topics = Path(topics).resolve() if topics else self.root / '.archa/topics'
        base = self.root / '.archa/topics'
        if self.topics != base and self.topics.parent != base:
            raise ValueError('topics must be .archa/topics or one topic within it')

    def workspace(self, topic):
        workspace = TopicWorkspace(self.root, topic)
        if self.topics != self.root / '.archa/topics' and workspace.path != self.topics:
            raise ObserverError(404, 'not_found', 'Topic outside selected directory')
        if not workspace.path.is_dir():
            raise ObserverError(404, 'not_found', 'Topic not found')
        return workspace

    def overview(self):
        paths = sorted(self.topics.iterdir()) if self.topics == self.root / '.archa/topics' and self.topics.exists() else [self.topics]
        topics = []
        for path in paths:
            if not path.is_dir():
                continue
            try:
                topics.append(self.workspace(path.name).status())
            except (ValueError, OSError) as exc:
                topics.append({'topic': path.name, 'error': str(exc)})
        return dict(project=self.root.name, demo=self.demo, topics=topics)

    def detail(self, topic):
        workspace = self.workspace(topic)
        while True:
            marker = workspace.prepared_publication()
            detail = self._detail(workspace, unpublished_materials(workspace, marker))
            if marker == workspace.prepared_publication():
                return detail

    def _detail(self, workspace, unpublished):
        value = workspace.status()
        rounds = []
        for directory in sorted((workspace.path / 'steps').iterdir()):
            number = int(directory.name[5:])
            materials = [self.material(path) for path in sorted(directory.iterdir())
                         if path not in unpublished and path.is_file() and not path.name.startswith('.')]
            attempts = [self.attempt(path) for path in attempt_paths(directory)
                        if (path / 'receipt.json').is_file()]
            latest = {item['role']: item for item in attempts}
            logs = []
            for role in ROLES:
                if role in latest:
                    logs.append({'role': role, **latest[role]['log']})
                elif (directory / f'.{role}.log').is_file():
                    logs.append({'role': role, **self.material(directory / f'.{role}.log')})
            result = directory / 'result.md'
            rounds.append(dict(number=number, completed=result not in unpublished and result.exists(),
                               materials=materials, logs=logs, attempts=attempts,
                               latest_attempt=attempts[-1]['id'] if attempts else None))
        pending = next((item for item in rounds if item['number'] == value['current_round'] and not item['completed']), None)
        current_probe = next((item for item in pending['materials'] if item['name'] == 'probe.md'), None) if pending else None
        return dict(**value, current_probe=current_probe, rounds=sorted(rounds, key=lambda item: item['number']),
                    materials=[self.material(workspace.path / name) for name in ('GOAL.md', 'STATE.md', 'PROGRESS_LOG.md')
                               if (workspace.path / name).is_file() and workspace.path / name not in unpublished])

    def attempt(self, path):
        def reference(file):
            return dict(name=file.name, path=file.relative_to(self.root).as_posix())

        receipt = self.readable_path((path / 'receipt.json').relative_to(self.root))
        data = json.loads(receipt.read_text(encoding='utf-8'))
        events = path / 'worker.events.jsonl'
        return dict(
            id=path.name, role=path.name.split('-', 1)[1], repair=data['repair'],
            prompt=reference(path / 'prompt.md'), log=reference(path / 'worker.log'),
            trace=reference(events) if events.is_file() else None, receipt=reference(receipt),
            drafts=[reference(path / 'drafts' / name) for name in DRAFTS
                    if (path / 'drafts' / name).is_file()],
            published=[reference(self.root / material) for material in data['publication'].get('materials', [])],
        )

    def material(self, path):
        return dict(name=path.name, path=path.relative_to(self.root).as_posix(),
                    **(reading(self.readable_path(path.relative_to(self.root))) if path.suffix.lower() == '.md' else {}))

    def readable_path(self, path, *, events=False):
        candidate = (self.root / path).resolve()
        if not candidate.is_relative_to(self.root) or candidate == self.root:
            raise ObserverError(403, 'outside_material_roots', 'Material must stay within the project')
        relative = candidate.relative_to(self.root)
        if relative.parts[0] == '.git' or (relative.parts[0] == '.archa' and not candidate.is_relative_to(self.topics)):
            raise ObserverError(403, 'outside_material_roots', 'Private runtime files are not materials')
        if relative.parts[0] == '.archa':
            hidden = [part for part in relative.parts[1:] if part.startswith('.')]
            allowed = {f'.{role}.log' for role in ROLES}
            if events:
                allowed.update(f'.{role}.events.jsonl' for role in ROLES)
            legacy = len(hidden) == 1 and hidden[0] in allowed
            if hidden and not (legacy or attempt_material(relative.parts)):
                raise ObserverError(403, 'outside_material_roots', 'Unpublished runtime files are not materials')
        if not candidate.is_file():
            raise ObserverError(404, 'not_found', 'Material not found')
        return candidate

    def events(self, topic, step, role, after_seq=0, stream=None, attempt=None):
        workspace = self.workspace(topic)
        directory = workspace.path / 'steps' / f'step-{step:02d}'
        if step < 1 or not directory.is_dir():
            raise ObserverError(404, 'not_found', 'Round not found')
        archived = next((path for path in reversed(attempt_paths(directory, role))
                         if (attempt is None or path.name == attempt) and (path / 'receipt.json').is_file()), None)
        if attempt is not None and archived is None:
            raise ObserverError(404, 'not_found', 'Attempt not found')
        path = archived / 'worker.events.jsonl' if archived else directory / f'.{role}.events.jsonl'
        log = archived / 'worker.log' if archived else directory / f'.{role}.log'
        diagnostic = None
        if log.exists():
            log = self.readable_path(log.relative_to(self.root))
            with log.open('rb') as source:
                head = source.read(8192)
                source.seek(max(0, os.fstat(source.fileno()).st_size - 8192))
                tail = source.read(8192)
            diagnostics = [line for line in (head + tail).decode('utf-8', errors='replace').splitlines()
                           if line.startswith('Telemetry incomplete:')]
            diagnostic = diagnostics[-1] if diagnostics else None
        current, selected, more, cursor = None, [], False, 0
        if path.exists() and not (diagnostic and 'unpublished stream:' in diagnostic):
            path = self.readable_path(path.relative_to(self.root), events=True)
            # One open descriptor pins one invocation across atomic replacement.
            with path.open('rb') as source:
                for raw in source:
                    if not raw.endswith(b'\n'):
                        break
                    try:
                        event = json.loads(raw)
                        if set(event) != {'seq', 'ts', 'kind', 'title', 'status', 'detail'} or not isinstance(event['seq'], int):
                            raise ValueError('invalid event fields')
                        if current is None:
                            if event['seq'] != 1 or event['title'] != 'started':
                                raise ValueError('missing start event')
                            current = event['ts']
                            cursor = after_seq if stream == current else 0
                        if event['kind'] == 'diagnostic' and event['title'] == 'Trace incomplete':
                            diagnostic = f'Trace incomplete: {event["detail"]}'
                        if event['seq'] <= cursor:
                            continue
                        if len(selected) == 200:
                            more = True
                            break
                        selected.append(event)
                    except (ValueError, TypeError, UnicodeDecodeError) as exc:
                        diagnostic = f'Trace incomplete: {path.name}: {exc}'
                        break
        return dict(stream=current, reset=stream != current, events=selected,
                    next_seq=selected[-1]['seq'] if selected else cursor, more=more,
                    diagnostic=diagnostic)

    def content(self, path, offset=0, limit=262144):
        candidate = self.readable_path(path)
        relative = candidate.relative_to(self.root)
        workspace = None
        if (relative.parts[:2] == ('.archa', 'topics') and len(relative.parts) >= 4
                and relative.name in {'STATE.md', 'probe.md', 'result.md', 'outcome.json',
                                      'decision.json', 'candidate.json', 'candidate.patch'}):
            workspace = TopicWorkspace(self.root, relative.parts[2])
            if candidate in unpublished_materials(workspace, workspace.prepared_publication()):
                raise ObserverError(404, 'not_found', 'Material publication is pending')
        with candidate.open('rb') as stream:
            stat = os.fstat(stream.fileno())
            if offset > stat.st_size:
                offset = 0  # A new invocation can replace this role's log.
            stream.seek(offset)
            chunk = stream.read(limit)
            decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
            text = decoder.decode(chunk, final=False)
            while decoder.getstate()[0]:
                extra = stream.read(1)
                if not extra:
                    break
                chunk += extra
                text += decoder.decode(extra, final=False)
            more = bool(stream.read(1))
        if workspace and candidate in unpublished_materials(workspace, workspace.prepared_publication()):
            raise ObserverError(404, 'not_found', 'Material publication is pending')
        pending = decoder.getstate()[0]
        return dict(path=relative.as_posix(), text=text,
                    **({'file_id': f'{stat.st_dev}:{stat.st_ino}'} if candidate.suffix == '.log' else {}),
                    offset=offset, next_offset=offset + len(chunk) - len(pending), more=more or bool(pending))
