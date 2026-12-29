"""Run an isolated interpreter with explicit output and lifetime ownership."""

import math
import os
import signal
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import BinaryIO


@dataclass(frozen=True)
class ProcessResult:
    returncode: int
    timed_out: bool = False


def run_process(
    command: Sequence[str],
    *,
    cwd: Path,
    stdout: BinaryIO,
    stderr: BinaryIO,
    timeout: float,
    on_poll: Callable[[], None] | None = None,
) -> ProcessResult:
    """Run a child with closed stdin and caller-owned output files."""
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Timeout must be a positive finite number of seconds")
    deadline = monotonic() + timeout
    environment = None
    if os.name == "nt" and sys.prefix != sys.base_prefix and command and command[0] == sys.executable:
        # Like multiprocessing on Windows, launch the interpreter directly so
        # the process handle belongs to the worker instead of the venv redirector.
        environment = dict(os.environ, __PYVENV_LAUNCHER__=sys.executable)
        command = (sys._base_executable, *command[1:])
    with subprocess.Popen(
        command,
        cwd=cwd,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
        start_new_session=os.name == "posix",
    ) as process:
        try:
            returncode = process.poll()
            while returncode is None:
                if on_poll is not None:
                    on_poll()
                remaining = max(0.0, deadline - monotonic())
                try:
                    returncode = process.wait(
                        timeout=min(remaining, 0.05)
                        if on_poll is not None
                        else remaining
                    )
                except subprocess.TimeoutExpired:
                    if monotonic() >= deadline:
                        _stop(process)
                        if on_poll is not None:
                            on_poll()
                        return ProcessResult(process.returncode, timed_out=True)
            if on_poll is not None:
                on_poll()
            return ProcessResult(returncode)
        except BaseException:
            if process.returncode is None:
                _stop(process)
            raise


def _stop(process: subprocess.Popen) -> None:
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except ProcessLookupError:
        pass
    process.wait()
