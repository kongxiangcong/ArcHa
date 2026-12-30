"""File-protocol Workers with direct process logs and owned process lifetimes."""
import os
import re
import subprocess

from ..core.platform import Process
from .providers import ProviderRequest, configuration, launch
from .telemetry import Telemetry
from .log_tail import LogTail

TRANSIENT_PATTERNS = re.compile(
    r'(?:\b429\b|too many requests|rate[ _-]?limit|usage_limit_reached|'
    r'requests per min|tokens per min|'
    r'\b50[234]\b|bad gateway|service unavailable|gateway timeout|'
    r'overloaded|server_error|internal server error|'
    r'connection reset|econnreset|etimedout|timed out connecting|'
    r'temporary failure in name resolution)',
    re.I,
)
RETRY_AFTER_RE = re.compile(
    r'(?:retry[-_ ]after\s*[:=]\s*(\d+(?:\.\d+)?)|'
    r'try again in\s+(\d+(?:\.\d+)?)\s*(ms|s|sec|seconds|m|min|minutes)?)',
    re.I,
)
MAX_RETRY_AFTER_SECONDS = 600.0


class TransientWorkerError(ValueError):
    """A retryable upstream rate-limit, server, or transport failure."""

    def __init__(self, message, *, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


def _read_tail(path, limit=8192):
    if path is None or not path.is_file():
        return ''
    try:
        with path.open('rb') as stream:
            size = path.stat().st_size
            if size > limit:
                stream.seek(size - limit)
            return stream.read(limit).decode('utf-8', errors='replace')
    except OSError:
        return ''


def _parse_retry_after(text):
    match = RETRY_AFTER_RE.search(text)
    if not match:
        return None
    if match.group(1) is not None:
        seconds = float(match.group(1))
    else:
        seconds = float(match.group(2))
        unit = (match.group(3) or 's').lower()
        if unit == 'ms':
            seconds /= 1000.0
        elif unit in ('m', 'min', 'minutes'):
            seconds *= 60.0
    if seconds < 0:
        return None
    return min(seconds, MAX_RETRY_AFTER_SECONDS)


def classify_transient(errors, stderr_file):
    parts = [*(errors or ()), _read_tail(stderr_file)]
    combined = '\n'.join(part for part in parts if part)
    if not combined or not TRANSIENT_PATTERNS.search(combined):
        return False, None
    return True, _parse_retry_after(combined)


def invoke(workspace, role, state_file, output_file, attempt, *, workdir=None):
    log_file, prompt_file = attempt.path / 'worker.log', attempt.path / 'prompt.md'
    stderr_file = None
    command = None
    telemetry = None
    tail = None
    outcome, code, context = 'failed', None, None
    try:
        spec = configuration(workspace)['expert' if role.startswith('expert') else role]
        telemetry = Telemetry(log_file, role, spec['provider'])
        tail = LogTail(telemetry, spec['provider'])
        separate_stderr = spec['provider'] == 'codex'
        if separate_stderr:
            stderr_file = attempt.path / 'worker.stderr.log'
        try:
            command = launch(ProviderRequest(role, workdir or workspace.project, workspace.path, prompt_file,
                                             state_file, output_file, spec))
            timed_out = False
            cancel_reason = None
            with log_file.open('ab') as log, prompt_file.open('rb') as source:
                err_stream = stderr_file.open('ab') if separate_stderr else None
                try:
                    with Process(command.argv, cwd=command.cwd, env={**os.environ, **command.env},
                                 stdin=source, stdout=log, stderr=err_stream or log) as process:
                        try:
                            code = process.wait(timeout=spec['timeout_seconds'])
                        except subprocess.TimeoutExpired:
                            timed_out = True
                        finally:
                            process.kill_tree()
                            code = process.returncode
                        cancel_reason = process.cancel_reason
                finally:
                    if err_stream is not None:
                        err_stream.close()
            tail.finish()
            if stderr_file is not None:
                try:
                    if stderr_file.is_file() and stderr_file.stat().st_size == 0:
                        stderr_file.unlink()
                        stderr_file = None
                except OSError:
                    pass
            if timed_out:
                outcome = 'timed_out'
                raise ValueError(role + ': Worker timed out; see ' + str(log_file))
            if cancel_reason:
                outcome = 'cancelled'
                raise ValueError(role + ': Worker interrupted: ' + cancel_reason)
            if code:
                logs = f'{log_file} and {stderr_file}' if stderr_file is not None else str(log_file)
                message = f'{role}: Worker exited with code {code}; see {logs}'
                if spec['provider'] == 'codex':
                    transient, retry_after = classify_transient(tail.parser.errors, stderr_file)
                    if transient:
                        raise TransientWorkerError(message, retry_after=retry_after)
                raise ValueError(message)
            outcome = 'completed'
        except (OSError, ValueError) as exc:
            context = str(exc)
            if 'cancelled before process startup' in context:
                outcome = 'cancelled'
            raise
        finally:
            tail.finish()
            telemetry.finish(outcome, code, context)
    except (OSError, ValueError) as exc:
        context = str(exc)
        raise
    finally:
        elapsed = getattr(telemetry, 'elapsed_seconds', None) if telemetry is not None else None
        usage = tail.parser.usage if tail is not None else None
        attempt.record_exit(outcome, code, context, elapsed_seconds=elapsed, usage=usage)
        if command is not None:
            for path in command.cleanup_paths:
                path.unlink(missing_ok=True)
