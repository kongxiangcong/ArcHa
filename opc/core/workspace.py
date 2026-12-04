"""Topic authoritative documents and prepared-output publication."""
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import time
from urllib.parse import urlsplit

from . import candidates
from .attempts import Attempt, attempt_paths
from .platform import lock_writer, unlock_writer
from ..scaffold.templates import STATE, goal_template

STATUSES = {'IN_PROGRESS', 'COMPLETED', 'BLOCKED', 'BUDGET_EXHAUSTED'}
EXPERT_COMMIT = '.staging.commit'
REVIEW_COMMIT = '.staging.review.commit'
RESULT_COMMIT = '.staging.result.commit'


class DeliveryError(ValueError):
    """A repairable problem in a draft's delivery format."""


def draft_text(path):
    try:
        text = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        text = ''
    except UnicodeDecodeError as exc:
        raise DeliveryError(f'{path}: expected UTF-8 text') from exc
    if not text.strip():
        raise DeliveryError(f'missing or blank required output: {path}')
    return text


def draft_json(path):
    try:
        data = json.loads(draft_text(path))
    except json.JSONDecodeError as exc:
        raise DeliveryError(f'{path}: {exc}') from exc
    if not isinstance(data, dict):
        raise DeliveryError(f'{path}: expected a JSON object')
    return data


def check_stage(stage, names):
    unexpected = sorted(path for path in stage.iterdir() if path.name not in names)
    if unexpected:
        entries = ', '.join(map(str, unexpected))
        raise DeliveryError(f'undeclared staged material: {entries}. '
                            f'Move supporting material to the round directory {stage.parent}.')


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def previous_round(directory):
    return directory.with_name(f'step-{int(directory.name[5:]) - 1:02d}')


def review_round(directory, *, finalize=False, revise=False):
    target = directory if finalize else previous_round(directory)
    if not revise and (target / 'result.md').exists() and not (target / 'decision.json').exists():
        return target


def publication_review(marker):
    if marker is not None and marker.name == REVIEW_COMMIT:
        directory = marker.parent
        return directory if (directory / 'result.md').exists() else previous_round(directory)


def extract_handoff(text):
    """Return the original first Handoff section, including its heading."""
    heading = re.match(r'\A\s*(?:#[ \t]+[^\n]+\n\s*)?(##[ \t]+Handoff[ \t]*\n)', text)
    if heading is None:
        return None
    body = text[heading.end():]
    fence = ''
    for line in re.finditer(r'(?m)^ {0,3}(`{3,}|~{3,})([^\n]*)|^#{1,2}[ \t]+', body):
        marks, rest = line.groups()
        if fence:
            if marks and marks.startswith(fence) and not rest.strip():
                fence = ''
        elif marks:
            if marks[0] != '`' or '`' not in rest:
                fence = marks
        else:
            body = body[:line.start()]
            break
    if body.strip():
        return heading[1] + body


def committed_document(path, checked, *, handoff=False):
    if checked is not None:
        stat = path.stat()
        stamp = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        previous = checked.get(path)
        if previous is not None and previous[0] == stamp and (previous[1] or not handoff):
            return previous[2]
    text = path.read_text(encoding='utf-8')
    if not text.strip():
        raise ValueError('empty committed document: ' + str(path))
    section = extract_handoff(text) if handoff else None
    if checked is not None:
        checked[path] = (stamp, handoff, section)
    return section


def parse_state(text):
    lines = text.splitlines()
    if not lines or lines[0] != '# Exploration State':
        raise ValueError('STATE.md: missing # Exploration State header')
    header = []
    for line in lines[1:]:
        if not line.strip():
            break
        header.append(line)
    values = {}
    for line in header:
        key, separator, value = line.partition(':')
        if not separator or key not in {'STATUS', 'MAX_ROUNDS'}:
            raise ValueError('STATE.md: invalid metadata: ' + line)
        if key in values:
            raise ValueError('STATE.md: duplicate ' + key)
        values[key] = value.strip()
    for key in ('STATUS', 'MAX_ROUNDS'):
        if key not in values:
            raise ValueError('STATE.md: missing ' + key)
    if values['STATUS'] not in STATUSES:
        raise ValueError('STATE.md: invalid STATUS')
    if not re.fullmatch('[1-9][0-9]*', values['MAX_ROUNDS']):
        raise ValueError('STATE.md: MAX_ROUNDS must be a positive integer')
    return values['STATUS'], int(values['MAX_ROUNDS'])


def replace_state_header(text, state, budget):
    """Replace validated metadata while retaining the cognitive body verbatim."""
    lines = text.splitlines(keepends=True)
    end = next((i for i, line in enumerate(lines[1:], 1) if not line.strip()), len(lines))
    return state_header(state, budget) + ''.join(lines[end:])


def state_header(state, budget):
    return f'# Exploration State\nSTATUS: {state}\nMAX_ROUNDS: {budget}\n'


class TopicWorkspace:
    def __init__(self, project, topic):
        self.project = Path(project).resolve()
        if not self.project.is_dir():
            raise ValueError('project must be an existing directory')
        if not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', topic):
            raise ValueError('topic must be a lowercase portable slug')
        self.topic = topic
        self.control = self.project / '.archa'
        self.path = self.control / 'topics' / topic
        if self.path.resolve() != self.path:
            raise ValueError('topic path must not be redirected')

    @contextmanager
    def writer(self):
        self.control.mkdir(exist_ok=True)
        fd = os.open(self.control / '.run.lock', os.O_CREAT | os.O_RDWR, 0o644)
        locked = False
        try:
            try:
                lock_writer(fd)
                locked = True
            except BlockingIOError:
                raise ValueError('project execution lock is held') from None
            yield
        finally:
            if locked:
                unlock_writer(fd)
            os.close(fd)

    def initialize(self, goal='', max_rounds=10, template='default', *, git_worktrees=False):
        if max_rounds <= 0:
            raise ValueError('MAX_ROUNDS must be a positive integer')
        goal_text = goal_template(template).format(goal=goal)
        with self.writer():
            self.path.mkdir(parents=True, exist_ok=True)
            (self.path / 'steps').mkdir(exist_ok=True)
            if git_worktrees:
                if not (self.path / '.git-worktrees').exists() and self.rounds():
                    raise ValueError('enable git-worktrees before the first probe')
                candidates.enable(self)
            defaults = json.loads((Path(__file__).parents[1] / 'scaffold/workers.json').read_text())
            files = {self.path / 'GOAL.md': goal_text,
                     self.path / 'STATE.md': STATE.format(max_rounds=max_rounds),
                     self.control / 'workers.json': json.dumps(defaults, indent=2) + '\n'}
            for path, text in files.items():
                if not path.exists():
                    path.write_text(text, encoding='utf-8')
        return self.status()

    def state(self):
        return parse_state((self.path / 'STATE.md').read_text(encoding='utf-8'))

    def rounds(self):
        rounds = self._rounds(self.prepared_publication())
        self._round_documents(rounds)
        return rounds

    def _rounds(self, prepared):
        committed = []
        hidden_result = prepared.parent if prepared is not None and prepared.name == RESULT_COMMIT else None
        for directory in sorted((self.path / 'steps').iterdir()):
            if not directory.is_dir() or not directory.name.startswith('step-'):
                raise ValueError('invalid round directory: ' + directory.name)
            suffix = directory.name[5:]
            if not suffix.isdigit() or int(suffix) <= 0 or suffix != f'{int(suffix):02d}':
                raise ValueError('noncanonical round: ' + directory.name)
            probe, result = directory / 'probe.md', directory / 'result.md'
            has_result, has_probe = result.exists(), probe.exists()
            if has_result and not has_probe:
                raise ValueError('result without probe: ' + directory.name)
            if has_probe:
                committed.append((int(suffix), has_result and directory != hidden_result))
        committed.sort()
        for index, (number, complete) in enumerate(committed, 1):
            if number != index or (index < len(committed) and not complete):
                raise ValueError('rounds must be contiguous with at most one pending probe')
        return committed

    def _round_documents(self, rounds, checked=None):
        latest_result = next((number for number, complete in reversed(rounds) if complete), None)
        handoff = None
        for number, complete in rounds:
            directory = self.path / 'steps' / f'step-{number:02d}'
            committed_document(directory / 'probe.md', checked)
            if complete:
                latest = number == latest_result
                section = committed_document(directory / 'result.md', checked, handoff=latest)
                if latest:
                    handoff = section
        return handoff

    def status(self):
        status, _ = self._observation()
        return status

    def _observation(self, checked=None):
        while True:
            prepared = self.prepared_publication()
            state, budget = self.state()
            rounds = self._rounds(prepared)
            handoff = self._round_documents(rounds, checked)
            published = list(self.published_rounds(rounds, prepared))
            status = self._status(state, budget, rounds, prepared, published, handoff)
            # A commit marker fences reads of its official paths until publication completes.
            if prepared == self.prepared_publication():
                return status, published

    def _status(self, state, budget, rounds, prepared, published, handoff):
        completed = sum(complete for _, complete in rounds)
        if completed > budget or (rounds and not rounds[-1][1] and len(rounds) > budget):
            raise ValueError('MAX_ROUNDS does not cover committed rounds and pending probe')
        action = state.lower() if state != 'IN_PROGRESS' else (
            'executor' if rounds and not rounds[-1][1] else
            'expert_finalize' if completed == budget else 'expert')
        from .topic_control import activity
        error_path = self.path / '.last-error'
        try:
            error = error_path.read_text(encoding='utf-8')
        except FileNotFoundError:
            error = None
        runtime = activity(self)
        debug = (self.path / '.debug-probes').exists()
        current = (len(rounds) if action in {'executor', 'expert_finalize'} or state != 'IN_PROGRESS'
                   else completed + 1)
        if prepared:
            state, action = 'IN_PROGRESS', 'publishing'
            current = int(prepared.parent.name[5:])
        return dict(**runtime, debug_probes=debug,
                    probe_breakpoint=debug and action == 'executor' and runtime['activity'] == 'idle' and not error,
                    topic=self.topic, status=state, max_rounds=budget, error=error,
                    completed_rounds=completed, next_action=action,
                    current_round=current, publishing=prepared is not None, handoff=handoff,
                    **self._progress(published, prepared, state, len(rounds)))

    def prepared_publication(self):
        """The writer can have at most one prepared publication per topic."""
        return next((path for path in (self.path / 'steps').glob('step-*/.staging*.commit')
                     if path.name in (EXPERT_COMMIT, REVIEW_COMMIT, RESULT_COMMIT)), None)

    def published_rounds(self, rounds, prepared):
        """Read the formal round documents visible across the publication boundary."""
        hidden_result = prepared.parent if prepared is not None and prepared.name == RESULT_COMMIT else None
        hidden_review = publication_review(prepared)
        for number, complete in rounds:
            directory = self.path / 'steps' / f'step-{number:02d}'
            if complete and directory != hidden_result:
                outcome, decision = directory / 'outcome.json', directory / 'decision.json'
                yield (number, directory,
                       json.loads(outcome.read_text(encoding='utf-8')) if outcome.is_file() else None,
                       json.loads(decision.read_text(encoding='utf-8'))
                       if directory != hidden_review and decision.is_file() else None)

    def _progress(self, published, prepared, state, round_count):
        reviewed = 0
        known = True
        baseline = verdict = policy_state = None
        pending = False
        review_pending = publication_review(prepared)
        for number, directory, outcome, decision in published:
            # Only the latest result can still need review, including when its
            # review marker already covers a replaced decision or next probe.
            awaiting_review = directory == review_pending or (number == round_count and state == 'IN_PROGRESS')
            recorded = outcome is not None and (decision is not None or awaiting_review)
            known = known and recorded
            verdict = decision.get('verdict') if decision is not None else None
            if decision is not None:
                reviewed += 1
                policy_state = decision.get('policy_state', policy_state)
            pending = (outcome['kind'] == 'candidate' and decision is None) if recorded else None
            if not recorded:
                baseline = None
            elif outcome['kind'] == 'candidate':
                accepted = verdict is not None and verdict['decision'] == 'accept'
                if accepted or baseline is None:
                    if 'baseline_ref' in outcome:
                        baseline = outcome['candidate_ref' if accepted else 'baseline_ref']
                    else:
                        candidate = json.loads((directory / 'candidate.json').read_text(encoding='utf-8'))
                        baseline = candidate['commit' if accepted else 'base']
        if baseline is None and known and (self.path / '.git-worktrees').is_file():
            config = json.loads((self.path / '.git-worktrees').read_text(encoding='utf-8'))
            baseline = config.get('base') or self.git_baseline()
        return dict(reviewed_rounds=reviewed if known else None, pending_verdict=pending,
                    baseline_ref=baseline, verdict=verdict,
                    **({'policy_state': policy_state} if policy_state is not None else {}))

    def git_baseline(self, expected=None):
        ref = json.loads((self.path / '.git-worktrees').read_text(encoding='utf-8'))['ref']
        allowed = (expected,) if expected is not None else ()
        return candidates.check_baseline(self.project, self.path, ref, allowed)

    def wait_for_publications(self, after_seq=0, timeout=0):
        if after_seq < 0:
            raise ValueError('after-seq must be nonnegative')
        if timeout < 0 or not math.isfinite(timeout):
            raise ValueError('timeout must be finite and nonnegative')
        deadline = time.monotonic() + timeout
        checked = {}
        while True:
            status, published = self._observation(checked)
            latest_seq, notifications = self._publication_notifications(published, after_seq)
            ready = status['error'] is not None or (
                not status['publishing'] and (latest_seq > after_seq or status['status'] != 'IN_PROGRESS'))
            remaining = deadline - time.monotonic()
            if ready or remaining <= 0:
                return dict(**status, latest_seq=latest_seq, notifications=notifications, timed_out=not ready)
            time.sleep(min(.25, remaining))

    def _publication_notifications(self, published, after_seq):
        latest_seq, notifications = 0, []
        for number, directory, outcome, decision in published:
            step = directory.relative_to(self.project).as_posix()
            if outcome is not None:
                latest_seq = 2 * number - 1
                if latest_seq > after_seq:
                    notifications.append(dict(seq=latest_seq, round=number, kind='result',
                                              outcome=outcome, result_path=f'{step}/result.md'))
            if decision is not None:
                latest_seq = 2 * number
                if latest_seq > after_seq:
                    notifications.append(dict(seq=latest_seq, round=number, kind='review',
                                              decision_path=f'{step}/decision.json', **decision))
        return latest_seq, notifications

    def require_delivery_contract(self):
        for result in (self.path / 'steps').glob('step-*/result.md'):
            directory = result.parent
            if not (directory / 'outcome.json').is_file():
                raise ValueError(f'{directory}: missing outcome.json; historical rounds cannot be continued')
            number = int(directory.name[5:])
            following = directory.with_name(f'step-{number + 1:02d}')
            if (following / 'probe.md').exists() and not (directory / 'decision.json').is_file():
                raise ValueError(f'{directory}: missing decision.json; historical rounds cannot be continued')

    def check_reference(self, reference, context):
        if (not isinstance(reference, str) or not reference.strip()
                or '\x00' in reference or reference.splitlines() != [reference]):
            raise DeliveryError(f'{context}: expected a nonempty reference on one line')
        path = Path(reference)
        if path.is_absolute() or PureWindowsPath(reference).is_absolute():
            return None
        if re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:', reference):
            try:
                uri = urlsplit(reference)
            except ValueError as exc:
                raise DeliveryError(f'{context}: invalid external reference {reference!r}') from exc
            if (not (uri.netloc or uri.path) or any(char.isspace() for char in reference)
                    or (reference[len(uri.scheme):].startswith('://') and not uri.netloc and uri.scheme != 'file')):
                raise DeliveryError(f'{context}: invalid external reference {reference!r}')
            return None
        path = self.path / path
        try:
            resolved = path.resolve(strict=True)
        except (FileNotFoundError, NotADirectoryError) as exc:
            raise ValueError(f'{context}: referenced artifact is missing: {path}') from exc
        if not resolved.is_relative_to(self.path):
            raise DeliveryError(f'{context}: reference must be relative to the topic or external: {reference!r}')
        return resolved

    def resume(self, add_rounds=None):
        """Update user authorization under the caller's execution lifecycle lock."""
        if add_rounds is not None and (type(add_rounds) is not int or add_rounds <= 0):
            raise ValueError('add-rounds must be a positive integer')
        status = self.status()
        if status['status'] == 'COMPLETED':
            if add_rounds is not None:
                raise ValueError('COMPLETED topic cannot accept additional rounds')
            return
        state = status['status']
        if state == 'BLOCKED' or (state == 'BUDGET_EXHAUSTED' and add_rounds is not None):
            state = 'IN_PROGRESS'
        budget = status['max_rounds'] + (add_rounds or 0)
        if state == status['status'] and budget == status['max_rounds']:
            return
        path = self.path / 'STATE.md'
        temporary = self.path / '.STATE.resume.md'
        temporary.write_text(replace_state_header(path.read_text(encoding='utf-8'), state, budget),
                             encoding='utf-8')
        os.replace(temporary, path)

    def prepare_expert(self, directory, max_rounds, *, finalize=False, revise=False):
        """Validate the complete draft before entering recoverable publication."""
        stage = directory / '.staging.expert'
        check_stage(stage, ('STATE.md', 'decision.json', 'probe.md'))
        text = draft_text(stage / 'STATE.md')
        decision_path = stage / 'decision.json'
        decision = draft_json(decision_path)
        state = decision.get('status')
        if not isinstance(state, str) or state not in STATUSES:
            raise DeliveryError(f'{decision_path}: invalid status')
        if revise and state != 'IN_PROGRESS':
            raise DeliveryError('Revised probe must retain IN_PROGRESS status')
        if not finalize and state == 'BUDGET_EXHAUSTED':
            raise DeliveryError(f'{decision_path}: invalid normal-turn status')
        probe = stage / 'probe.md'
        if finalize:
            state = 'COMPLETED' if state == 'COMPLETED' else 'BUDGET_EXHAUSTED'
        if state == 'IN_PROGRESS':
            draft_text(probe)
            if (self.path / '.git-worktrees').exists():
                try:
                    candidates.mode(probe)
                except ValueError as exc:
                    raise DeliveryError(str(exc)) from exc

        review = review_round(directory, finalize=finalize, revise=revise)
        outcome = json.loads((review / 'outcome.json').read_text(encoding='utf-8')) if review else None
        needs_verdict = outcome is not None and outcome['kind'] == 'candidate'
        verdict = decision.get('verdict')
        if needs_verdict:
            if (not isinstance(verdict, dict) or verdict.get('decision') not in ('accept', 'reject')
                    or not isinstance(verdict.get('reason'), str) or not verdict['reason'].strip()):
                raise DeliveryError(f'{decision_path}: verdict requires accept or reject and a nonempty reason')
        elif 'verdict' in decision:
            raise DeliveryError(f'{decision_path}: unexpected verdict without a candidate to review')
        if 'policy_state' in decision and not isinstance(decision['policy_state'], dict):
            raise DeliveryError(f'{decision_path}: policy_state must be a JSON object')
        if needs_verdict and verdict['decision'] == 'accept' and not (self.path / '.git-worktrees').exists():
            self.check_reference(outcome['candidate_ref'], f'{review}: candidate_ref')

        if state != 'IN_PROGRESS':
            probe.unlink(missing_ok=True)
        (stage / 'STATE.md').write_text(state_header(state, max_rounds) + '\n' + text.lstrip('\n'), encoding='utf-8')
        if review:
            published = {'status': state}
            if needs_verdict:
                published['verdict'] = {'decision': verdict['decision'], 'reason': verdict['reason']}
            if 'policy_state' in decision:
                published['policy_state'] = decision['policy_state']
            write_json(decision_path, published)
        else:
            decision_path.unlink()
        commit = directory / (REVIEW_COMMIT if review else EXPERT_COMMIT)
        stage.rename(commit)
        return commit

    def prepare_result(self, directory, baseline_ref, candidate):
        stage = directory / '.staging.executor'
        check_stage(stage, ('result.md', 'outcome.json'))
        draft_text(stage / 'result.md')
        outcome_path = stage / 'outcome.json'
        outcome = draft_json(outcome_path)
        kind = outcome.get('kind')
        if kind not in ('diagnostic', 'candidate'):
            raise DeliveryError(f'{outcome_path}: kind must be diagnostic or candidate')
        candidate_record = directory / 'candidate.json'
        if kind == 'diagnostic' and candidate_record.exists():
            git_candidate = candidates.Candidate(self, directory)
            git_candidate.require_unchanged()
        published = {'kind': kind}
        if kind == 'candidate':
            if (self.path / '.git-worktrees').exists():
                if candidate is None:
                    raise ValueError(f'{outcome_path}: candidate requires a retained Git worktree')
            else:
                baseline, reference = outcome.get('baseline_ref'), outcome.get('candidate_ref')
                baseline_path = self.check_reference(baseline, f'{outcome_path}: baseline_ref')
                reference_path = self.check_reference(reference, f'{outcome_path}: candidate_ref')
                if baseline == reference or (baseline_path is not None and baseline_path == reference_path):
                    raise ValueError(f'{outcome_path}: baseline_ref and candidate_ref must be distinct')
                if baseline_ref is not None and baseline != baseline_ref:
                    raise ValueError(f'{outcome_path}: baseline_ref {baseline!r} must match confirmed baseline {baseline_ref!r}')
                published.update(baseline_ref=baseline, candidate_ref=reference)
        write_json(outcome_path, published)
        stage.rename(directory / RESULT_COMMIT)

    def check_prepared_references(self, commit):
        """Reconfirm referenced artifacts after interruption, even after a file replacement."""
        if commit.name == RESULT_COMMIT:
            staged = commit / 'outcome.json'
            path = staged if staged.exists() else commit.parent / staged.name
            outcome = json.loads(path.read_text(encoding='utf-8'))
            if outcome['kind'] == 'candidate':
                for key in ('baseline_ref', 'candidate_ref'):
                    self.check_reference(outcome[key], f'{path}: {key}')
        else:
            review = publication_review(commit)
            staged = commit / 'decision.json'
            path = staged if staged.exists() else review / staged.name
            verdict = json.loads(path.read_text(encoding='utf-8')).get('verdict')
            if verdict and verdict['decision'] == 'accept':
                outcome = json.loads((review / 'outcome.json').read_text(encoding='utf-8'))
                self.check_reference(outcome['candidate_ref'], f'{review}: candidate_ref')

    def recover(self, *, publish=True):
        """Under the writer lock, after owned processes have ended, finish publication."""
        git_mode = (self.path / '.git-worktrees').exists()
        for directory in sorted((self.path / "steps").glob("step-*")):
            attempts = attempt_paths(directory)
            attempt = Attempt(attempts[-1]) if attempts else None
            publication = (attempt.read()['publication']['status']
                           if attempt and attempt.receipt.exists() else None)
            if publish:
                try:
                    for name in (EXPERT_COMMIT, REVIEW_COMMIT):
                        commit = directory / name
                        if commit.exists():
                            if name == REVIEW_COMMIT and not git_mode:
                                self.check_prepared_references(commit)
                            self.publish_expert(commit)
                    commit = directory / RESULT_COMMIT
                    if commit.exists():
                        if not git_mode:
                            self.check_prepared_references(commit)
                        self.publish_result(directory)
                except (OSError, ValueError) as exc:
                    if publication == 'pending':
                        attempt.publication_failed(exc)
                    # Recovery precedes creation of the new execution record.
                    (self.path / '.last-error').write_text(str(exc), encoding='utf-8')
                    raise
            stages = ('.staging.expert', '.staging.executor')
            staged = False
            for name in stages:
                stage = directory / name
                if stage.exists():
                    staged = True
                    if publication in ('unsubmitted', 'pending'):
                        attempt.preserve_draft(stage, 'Interrupted before delivery was prepared', interrupted=True)
                    shutil.rmtree(stage)
            if publication == 'pending' and not staged and not any(
                    (directory / name).exists() for name in (EXPERT_COMMIT, REVIEW_COMMIT, RESULT_COMMIT)):
                attempt.published(self.project)
            for name in (".expert.prompt.md",
                         ".executor.prompt.md", ".expert_finalize.prompt.md", ".expert_revise.prompt.md"):
                (directory / name).unlink(missing_ok=True)

    def publish_expert(self, commit):
        directory = commit.parent
        if commit.name == REVIEW_COMMIT:
            staged = commit / 'decision.json'
            target = publication_review(commit)
            published = target / staged.name
            decision = staged if staged.exists() else published
            verdict = json.loads(decision.read_text(encoding='utf-8')).get('verdict')
            if verdict and (self.path / '.git-worktrees').exists():
                candidates.Candidate(self, target).apply(verdict['decision'])
            if decision == staged:
                os.replace(staged, published)
        for name, target in [('STATE.md', self.path / 'STATE.md'), ('probe.md', directory / 'probe.md')]:
            source = commit / name
            if source.exists():
                os.replace(source, target)
        commit.rmdir()

    def publish_result(self, directory):
        commit = directory / RESULT_COMMIT
        staged = commit / 'outcome.json'
        published = directory / staged.name
        outcome = staged if staged.exists() else published
        if (self.path / '.git-worktrees').exists():
            kind = json.loads(outcome.read_text(encoding='utf-8'))['kind']
            if kind == 'candidate':
                git_candidate = candidates.Candidate(self, directory)
                git_candidate.check_baseline(git_candidate.data['base'])
                if outcome == staged:
                    git_candidate.snapshot()
                else:
                    git_candidate.require_snapshot()
            elif (directory / 'candidate.json').exists():
                candidates.Candidate(self, directory).discard_unchanged()
        if outcome == staged:
            os.replace(staged, published)
        result = commit / 'result.md'
        if result.exists():
            os.replace(result, directory / result.name)
        commit.rmdir()
