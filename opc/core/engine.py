"""Single role dispatch with explicit prepared and published output boundaries."""
from contextlib import contextmanager
import re
import shutil
import time
from . import candidates
from .attempts import Attempt
from .workspace import DeliveryError, TopicWorkspace, draft_text, review_round
from ..adapters.prompts import prompt
from ..adapters.providers import configuration
from ..adapters.worker import TransientWorkerError, invoke


def _clear_stage(stage):
    for entry in list(stage.iterdir()):
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink(missing_ok=True)


def _sleep_cooperative(workspace, seconds, check_stop):
    deadline = time.monotonic() + seconds
    while True:
        check_stop(workspace)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(.2, remaining))


class TopicEngine:
    def __init__(self, project, topic):
        self.workspace = TopicWorkspace(project, topic)

    def run(self, debug_probes=None):
        with self.lifecycle():
            self.run_locked(self.configure_debug(debug_probes))
        return self.workspace.status()

    def resume(self, add_rounds=None, debug_probes=None):
        with self.lifecycle():
            self.workspace.resume(add_rounds)
            self.run_locked(self.configure_debug(debug_probes))
        return self.workspace.status()

    def revise(self, feedback):
        with self.lifecycle('expert_revise'):
            self.prepare_revision(feedback)
            self.step_locked(revise=True)
        return self.workspace.status()

    def prepare_revision(self, feedback):
        w = self.workspace
        status = w.status()
        if not isinstance(feedback, str) or not feedback.strip():
            raise ValueError('feedback must contain a direction for the current probe')
        if not status['debug_probes'] or status['next_action'] != 'executor':
            raise ValueError('revise requires a pending probe in debug mode')
        directory = w.path / 'steps' / f'step-{status["current_round"]:02d}'
        if (directory / 'candidate.json').exists():
            raise ValueError('cannot revise a probe after its candidate has started')
        (directory / 'feedback.md').write_text(feedback.strip(), encoding='utf-8')

    def configure_debug(self, enabled):
        """Persist explicit user selection under the execution lock."""
        path = self.workspace.path / '.debug-probes'
        newly_enabled = enabled is True and not path.exists()
        if enabled is True:
            path.touch(exist_ok=True)
        elif enabled is False:
            path.unlink(missing_ok=True)
        return newly_enabled

    def run_locked(self, pause_existing=False):
        status = self.workspace.status()
        if pause_existing and status['next_action'] == 'executor':
            return status
        while status['status'] == 'IN_PROGRESS':
            status = self.step_locked()
            if status['debug_probes'] and status['next_action'] == 'executor':
                break
        return status

    def step(self):
        with self.lifecycle():
            self.step_locked()
        return self.workspace.status()

    @contextmanager
    def lifecycle(self, role=None):
        from .topic_control import lifecycle
        with lifecycle(self.workspace, role=role):
            self.workspace.require_delivery_contract()
            yield

    def step_locked(self, *, revise=False):
        """Dispatch once with the project lock held and recovery complete."""
        w = self.workspace
        from .topic_control import check_stop
        check_stop(w)
        status = w.status()
        role = 'expert_revise' if revise else status['next_action']
        if role not in {'expert', 'executor', 'expert_finalize', 'expert_revise'}:
            return status
        goal = (w.path / 'GOAL.md').read_text()
        # A template with headings but no content is not an exploration goal.
        if not any(line.strip() and not line.startswith('#') for line in re.sub(r'<!--.*?-->', '', goal, flags=re.S).splitlines()):
            raise ValueError('GOAL.md is empty; fill Objective, Environment entry and Completion criteria')
        directory = w.path / 'steps' / f'step-{status["current_round"]:02d}'
        directory.mkdir(exist_ok=True)
        expert = role.startswith('expert')
        git_worktrees = (w.path / '.git-worktrees').exists()
        baseline = status['baseline_ref']
        candidate = None
        if role == 'executor':
            if git_worktrees:
                baseline = w.git_baseline(baseline)
                if candidates.mode(directory / 'probe.md'):
                    candidate = candidates.Candidate(w, directory, base=baseline)
                    candidate.prepare()
                elif (directory / 'candidate.json').exists():
                    raise ValueError('started candidate requires its original worktree probe')
            elif baseline is not None:
                w.check_reference(baseline, f'{directory}: current baseline')
        stage = directory / ('.staging.expert' if expert else '.staging.executor')
        stage.mkdir()
        if expert:
            state_file = stage / 'STATE.md'
            output_file = state_file if role == 'expert_finalize' else stage / 'probe.md'
        else:
            state_file, output_file = w.path / 'STATE.md', stage / 'result.md'
        finalize = role == 'expert_finalize'
        review = None
        if expert:
            body = state_file
            targets = [w.path / 'STATE.md']
            if not finalize:
                targets.append(directory / 'probe.md')
            review = review_round(directory, finalize=finalize, revise=revise)
            if review:
                targets.append(review / 'decision.json')
        else:
            body = output_file
            targets = [directory / name for name in ('result.md', 'outcome.json', 'candidate.json', 'candidate.patch')]
        message = prompt(w, role, directory, state_file, output_file, status=status, review=review,
                         candidate=candidate, baseline=baseline)
        spec = configuration(w)['expert' if expert else 'executor']
        max_retries = spec.get('max_transient_retries', 0)
        base_delay = spec.get('retry_delay_seconds', 30)
        original_body = None
        commit = None
        for repair in (False, True):
            prepared = False
            for transient in range(max_retries + 1):
                check_stop(w)
                attempt = Attempt.start(directory, role, message, repair=repair)
                try:
                    invoke(w, role, state_file, output_file, attempt,
                           workdir=candidate.tree if candidate else w.project)
                    if repair and body.read_bytes() != original_body.read_bytes():
                        raise DeliveryError(f'{body}: repair changed the original body')
                    attempt.stage_publication(w.project, targets)
                    if expert:
                        commit = w.prepare_expert(directory, status['max_rounds'], finalize=finalize, revise=revise)
                    else:
                        w.prepare_result(directory, baseline, candidate)
                    prepared = True
                    break
                except TransientWorkerError as exc:
                    attempt.preserve_draft(stage, exc)
                    if transient >= max_retries:
                        raise
                    if repair:
                        shutil.copyfile(original_body, body)
                    else:
                        _clear_stage(stage)
                    delay = exc.retry_after if exc.retry_after is not None else min(base_delay * (2 ** transient), 300.0)
                    _sleep_cooperative(w, delay, check_stop)
                except DeliveryError as exc:
                    attempt.preserve_draft(stage, exc)
                    if repair:
                        raise
                    original_body = attempt.path / 'drafts' / body.name
                    try:
                        draft_text(original_body)
                    except DeliveryError:
                        raise exc from None
                    message = repair_prompt(role, body, exc, git_worktrees=git_worktrees,
                                            needs_verdict=bool(review and status['pending_verdict']))
                    break
                except (OSError, ValueError) as exc:
                    attempt.preserve_draft(stage, exc)
                    raise
            if prepared:
                break
        try:
            if expert:
                w.publish_expert(commit)
            else:
                w.publish_result(directory)
        except (OSError, ValueError) as exc:
            attempt.publication_failed(exc)
            raise
        attempt.published(w.project)
        return w.status()


def repair_prompt(role, body, error, *, git_worktrees, needs_verdict):
    if role.startswith('expert'):
        contract = 'Write decision.json as a JSON object with status. Include policy_state only if already decided.'
        if needs_verdict:
            contract += ' Include verdict with accept or reject and a nonempty reason.'
        else:
            contract += ' Do not include verdict for this turn.'
        if role != 'expert_finalize':
            contract += ' IN_PROGRESS requires a probe.md.'
    else:
        contract = 'Write outcome.json as a JSON object with kind diagnostic or candidate according to the draft.'
        if not git_worktrees:
            contract += ' Candidate outcomes require baseline_ref and candidate_ref for the measured comparison.'
    return (f'Role: {role}\nTask: repair delivery\nError: {error}\n'
            f'Existing draft body: {body}\nDeliver the required files in {body.parent}.\n{contract}\n'
            f'Reserve the staging directory for the declared delivery files. Move any existing supporting '
            f'material to {body.parent.parent}.\n'
            'Fix only the delivery error. Preserve the draft body and measured facts. Do not rerun the experiment.\n')
