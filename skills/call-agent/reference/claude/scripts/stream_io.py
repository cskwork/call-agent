"""Read streamed subprocess output with deadlines on Windows and Unix."""

from __future__ import annotations

from collections.abc import Iterator
import os
from queue import Empty, Full, Queue
import signal
import subprocess
import sys
from threading import Event, Thread
import time
from typing import Any, BinaryIO, TYPE_CHECKING

if TYPE_CHECKING or os.name == "nt":
    from windows_job import WindowsJob


# Wait for assignment before starting the actual CLI, so even an immediate
# grandchild is born inside the job. The rest of stdin belongs to that CLI.
_WINDOWS_LAUNCHER = """
import os, subprocess, sys

if os.read(0, 1) != b"1":
    sys.exit(127)
try:
    sys.exit(subprocess.call(sys.argv[1:]))
except OSError as error:
    print(f"failed to launch {sys.argv[1]}: {error}", file=sys.stderr)
    sys.exit(127)
"""


def resolve_executable(command: str, env: dict[str, str] | None = None) -> str:
    if os.name != "nt":
        return command
    name, suffix = os.path.splitext(command)
    if suffix and suffix.lower() != ".exe":
        raise OSError(f"expected a native .exe on Windows, got {command!r}")
    executable = name + ".exe"
    if os.path.dirname(command):
        return os.path.abspath(executable)
    # Look on PATH explicitly to avoid Windows' implicit workspace lookup.
    for directory in os.get_exec_path(env):
        if os.path.isabs(directory):
            candidate = os.path.join(directory, executable)
            if os.path.isfile(candidate):
                return candidate
    raise FileNotFoundError(f"{executable!r} was not found on PATH")


def _feed_stdin(pipe: BinaryIO, payload: bytes) -> None:
    try:
        with pipe:
            pipe.write(payload)
    except BrokenPipeError:
        pass


def start_process(command: list[str], *, input_data: bytes | None = None,
                  **options: Any) -> tuple[subprocess.Popen[bytes], WindowsJob | None]:
    if os.name != "nt":
        process = subprocess.Popen(
            command, stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL,
            start_new_session=True, **options,
        )
        if input_data is not None:
            assert process.stdin is not None
            Thread(target=_feed_stdin, args=(process.stdin, input_data), daemon=True).start()
        return process, None

    executable = resolve_executable(command[0], options.get("env"))
    job = WindowsJob()
    process = None
    try:
        process = subprocess.Popen(
            [sys.executable, "-I", "-c", _WINDOWS_LAUNCHER, executable, *command[1:]],
            stdin=subprocess.PIPE, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP, **options,
        )
        job.attach(process.pid)
        assert process.stdin is not None
        process.stdin.write(b"1")
        process.stdin.flush()
        if input_data is None:
            process.stdin.close()
        else:
            Thread(target=_feed_stdin, args=(process.stdin, input_data), daemon=True).start()
    except BaseException:
        try:
            if process is not None:
                process.kill()
                process.wait()
        finally:
            job.close()
        raise
    return process, job


class StreamTimeout(TimeoutError):
    def __init__(self, message: str, exit_code: int) -> None:
        super().__init__(message)
        self.exit_code = exit_code


def read_stream(fd: int, process: subprocess.Popen[bytes] | None,
                timeout: int, idle_timeout: int) -> Iterator[bytes]:
    chunks: Queue[bytes | OSError] = Queue(maxsize=8)
    stopped = Event()

    def pump() -> None:
        while not stopped.is_set():
            try:
                chunk: bytes | OSError = os.read(fd, 8192)
            except OSError as exc:
                chunk = exc
            while not stopped.is_set():
                try:
                    chunks.put(chunk, timeout=0.25)
                    break
                except Full:
                    continue
            if not chunk or isinstance(chunk, OSError):
                return

    # Windows select() supports sockets only. A blocking read in a daemon
    # thread lets the caller enforce both deadlines for anonymous pipes and stdin.
    Thread(target=pump, daemon=True).start()
    started = last_activity = time.monotonic()
    deadline = started + timeout

    def timeout_error() -> StreamTimeout:
        if idle_timeout and last_activity + idle_timeout < deadline:
            return StreamTimeout(f"stalled idle={int(time.monotonic() - last_activity)}s", 3)
        return StreamTimeout(f"timeout after {timeout}s", 124)

    try:
        while True:
            limit = min(deadline, last_activity + idle_timeout) if idle_timeout else deadline
            remaining = limit - time.monotonic()
            if remaining <= 0:
                raise timeout_error()
            try:
                chunk = chunks.get(timeout=min(0.25, remaining))
            except Empty:
                if process is not None and process.poll() is not None:
                    # An exited child can leave its pipe open in a descendant.
                    return
                continue
            if isinstance(chunk, OSError):
                raise chunk
            if not chunk:
                if process is not None and process.poll() is None:
                    try:
                        process.wait(timeout=max(0, limit - time.monotonic()))
                    except subprocess.TimeoutExpired as exc:
                        raise timeout_error() from exc
                return
            last_activity = time.monotonic()
            yield chunk
    finally:
        stopped.set()


def terminate_process(process: subprocess.Popen[bytes] | None, job: WindowsJob | None, *,
                      grace_signal: signal.Signals = signal.SIGTERM, grace_seconds: int = 3) -> None:
    if job is not None:
        job.close()
        assert process is not None
        process.wait(timeout=grace_seconds)
        return
    if process is None or process.poll() is not None:
        return

    try:
        os.killpg(process.pid, grace_signal)
    except (ProcessLookupError, PermissionError):
        process.send_signal(grace_signal)
    try:
        process.wait(timeout=grace_seconds)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            process.kill()
        try:
            process.wait(timeout=grace_seconds)
        except subprocess.TimeoutExpired:
            pass
