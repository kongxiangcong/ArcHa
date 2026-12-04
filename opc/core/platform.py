"""OS seams: nonblocking writer locks and owned subprocess trees.

No shell is introduced. Windows jobs are assigned while the child is suspended;
failure to establish containment aborts startup. POSIX uses a new session.
Neither mechanism is an OS sandbox against hostile code (e.g. POSIX setsid).
"""
from __future__ import annotations

import errno
import os
import shutil
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Callable
from pathlib import Path


def lock_writer(fd: int) -> None:
    if os.name == "nt":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            # Windows permits locking a byte beyond EOF. Never truncate this byte.
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise BlockingIOError("writer lock is held") from exc
            raise
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def unlock_writer(fd: int) -> None:
    if os.name == "nt":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_UN)


def observe_writer_lock(path: Path, controller_pid: int | None) -> tuple[bool | None, bool]:
    """Observe occupancy and whether the lock supports the controller claim."""
    try:
        fd = os.open(path, os.O_RDWR if os.name == "nt" else os.O_RDONLY)
    except FileNotFoundError:
        return False, False
    except PermissionError:
        return None, False
    try:
        try:
            lock_writer(fd)
        except BlockingIOError:
            if controller_pid is None:
                return True, False
            if not sys.platform.startswith("linux"):
                # Windows relies on the execution record and the process birth identity.
                return True, True
            stat = os.fstat(fd)
            device = os.major(stat.st_dev), os.minor(stat.st_dev), stat.st_ino
            try:
                with Path("/proc/locks").open() as locks:
                    for line in locks:
                        fields = line.split()
                        if fields[1:5] == ["FLOCK", "ADVISORY", "WRITE", str(controller_pid)]:
                            major, minor, inode = fields[5].split(":")
                            if (int(major, 16), int(minor, 16), int(inode)) == device:
                                return True, True
            except (FileNotFoundError, PermissionError):
                pass  # A lock may be visible even when its holder is outside this PID namespace.
            return True, False
        unlock_writer(fd)
        return False, False
    finally:
        os.close(fd)


@dataclass
class ExecutionControl:
    """One call's process boundary; each concurrent worker installs its own scope."""
    check: Callable[[], str | None]
    recorder: Callable
    cancelled: str | None = None
    unknown: str | None = None
    env: dict | None = None

    def record(self, process, state: str) -> None:
        self.recorder(process, state)


_EXECUTION: ContextVar[ExecutionControl | None] = ContextVar("opc_execution", default=None)


@contextmanager
def execution_control(check: Callable[[], str | None], *, recorder, env=None):
    scope = ExecutionControl(check, recorder=recorder, env=env)
    token = _EXECUTION.set(scope)
    try:
        yield scope
    finally:
        _EXECUTION.reset(token)


class Process(subprocess.Popen):
    """Popen with tree ownership; use as a context manager even on success."""

    def __init__(self, argv, **kwargs):
        self._job = None
        self._control = _EXECUTION.get()
        self.cancel_reason = None
        if self._control is not None:
            reason = self._control.check()
            if reason:
                self._control.cancelled = reason
                raise OSError("execution cancelled before process startup: " + reason)
        if os.name == "nt":
            executable = shutil.which(argv[0]) or argv[0]
            if executable.lower().endswith((".cmd", ".bat")):
                raise OSError("batch wrappers are not safe argv executables; configure the "
                              "native .exe or an explicit [node/python, script] binary prefix")
            from .windows import Job
            self._job = Job()
            kwargs["creationflags"] = 0x00000004  # CREATE_SUSPENDED
        else:
            kwargs["start_new_session"] = True
        try:
            if self._control is not None:
                self._control.record(self, "starting")
                kwargs["env"] = {**kwargs.get("env", os.environ), **(self._control.env or {})}
            super().__init__(argv, **kwargs)
            if self._job is not None:
                self._job.attach_and_resume(self)
            if self._control is not None:
                self._control.record(self, "running")
        except BaseException:
            try:
                if getattr(self, "pid", None) is not None:
                    # Registration can fail after descendants have started.
                    self._control = None
                    self.kill()  # Also handles a Windows child not yet assigned.
                    self.kill_tree()
            finally:
                if self._job is not None:
                    self._job.close()
            control = _EXECUTION.get()
            if control is not None:
                control.record(self, "ended")
            raise

    def wait(self, timeout=None):
        if self._control is None:
            return super().wait(timeout=timeout)
        deadline = time.monotonic() + timeout if timeout is not None else None
        while self.poll() is None:
            reason = self._control.check()
            if reason:
                self.cancel_reason = self._control.cancelled = reason
                if self._job is not None:
                    self._job.terminate()
                else:
                    try:
                        os.killpg(self.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                try:
                    super().wait(timeout=.2)
                except subprocess.TimeoutExpired:
                    self.kill_tree()
                self._control.record(self, "cancelled")
                return self.returncode
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                raise subprocess.TimeoutExpired(self.args, timeout)
            try:
                super().wait(timeout=min(.05, remaining) if remaining is not None else .05)
            except subprocess.TimeoutExpired:
                continue
        self._control.record(self, "cancelled" if self.cancel_reason else "completed")
        return self.returncode

    def communicate(self, input=None, timeout=None):
        # Popen's file-output communicate delegates to wait; PIPE output needs
        # bounded communicate retries as well, preserving its buffered bytes.
        if self._control is None or (self.stdout is None and self.stderr is None):
            return super().communicate(input, timeout=timeout)
        deadline = time.monotonic() + timeout if timeout is not None else None
        while True:
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                raise subprocess.TimeoutExpired(self.args, timeout)
            try:
                return super().communicate(input, timeout=min(.05, remaining) if remaining is not None else .05)
            except subprocess.TimeoutExpired:
                input = None
                if self._control.check():
                    self.wait()
                    return super().communicate(timeout=2)

    def kill_tree(self):
        try:
            if self._job is not None:
                self._job.terminate()
            else:
                try:
                    os.killpg(self.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            # A bounded wait leaves an unverifiable termination without a Call
            # receipt, so recovery keeps its workspace and blocks redispatch.
            super().wait(timeout=2)
            deadline = time.monotonic() + 2
            while self.tree_alive():
                if time.monotonic() >= deadline:
                    raise OSError("cannot confirm owned process tree has ended")
                time.sleep(.01)
        except (OSError, subprocess.TimeoutExpired) as exc:
            if self._control is not None:
                self._control.unknown = str(exc)
                self._control.record(self, "unknown")
            raise
        if self._control is not None:
            self._control.record(self, "ended")

    def tree_alive(self):
        if self._job is not None:
            return self._job.active_processes() != 0
        if sys.platform.startswith("linux"):
            # Zombies cannot write; orphan reaping belongs to the host's init.
            for entry in Path("/proc").iterdir():
                if not entry.name.isdigit():
                    continue
                try:
                    fields = (entry / "stat").read_text().rsplit(")", 1)[1].split()
                except (FileNotFoundError, ProcessLookupError):
                    continue
                if int(fields[2]) == self.pid and fields[0] not in {"Z", "X"}:
                    return True
            return False
        try:
            os.killpg(self.pid, 0)
            return True
        except ProcessLookupError:
            return False

    def __exit__(self, *args):
        try:
            self.kill_tree()
        finally:
            if self._job is not None:
                self._job.close()
            super().__exit__(*args)
