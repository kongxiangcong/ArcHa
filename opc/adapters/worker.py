"""File-protocol Workers with direct process logs and owned process lifetimes."""
import os
import subprocess

from ..core.platform import Process
from .providers import ProviderRequest, configuration, launch
from .telemetry import Telemetry
from .log_tail import LogTail


def invoke(workspace, role, state_file, output_file, attempt, *, workdir=None):
    log_file, prompt_file = attempt.path / 'worker.log', attempt.path / 'prompt.md'
    command = None
    outcome, code, context = 'failed', None, None
    try:
        spec = configuration(workspace)['expert' if role.startswith('expert') else role]
        telemetry = Telemetry(log_file, role, spec['provider'])
        tail = LogTail(telemetry, spec['provider'])
        try:
            command = launch(ProviderRequest(role, workdir or workspace.project, workspace.path, prompt_file,
                                             state_file, output_file, spec))
            with log_file.open('ab') as log, prompt_file.open('rb') as source:
                with Process(command.argv, cwd=command.cwd, env={**os.environ, **command.env},
                             stdin=source, stdout=log, stderr=log) as process:
                    try:
                        code = process.wait(timeout=spec['timeout_seconds'])
                    except subprocess.TimeoutExpired as exc:
                        outcome = 'timed_out'
                        raise ValueError(role + ': Worker timed out; see ' + str(log_file)) from exc
                    finally:
                        process.kill_tree()
                        code = process.returncode
                    if process.cancel_reason:
                        outcome = 'cancelled'
                        raise ValueError(role + ': Worker interrupted: ' + process.cancel_reason)
                    if code:
                        raise ValueError(f'{role}: Worker exited with code {code}; see {log_file}')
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
        attempt.record_exit(outcome, code, context)
        if command is not None:
            for path in command.cleanup_paths:
                path.unlink(missing_ok=True)
