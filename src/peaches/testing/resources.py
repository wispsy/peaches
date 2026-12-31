"""The built-in, test-scoped providers for native test functions."""

import io
import os
import sys
import tempfile
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from typing import NamedTuple
from unittest import mock

from .fixtures import fixture

_MISSING = object()


class _CaptureResult(NamedTuple):
    out: str
    err: str


class _TextCapture:
    def __init__(self, stdout, stderr):
        self.stdout = stdout
        self.stderr = stderr

    def readouterr(self) -> _CaptureResult:
        result = _CaptureResult(self.stdout.getvalue(), self.stderr.getvalue())
        for stream in (self.stdout, self.stderr):
            stream.seek(0)
            stream.truncate()
        return result


class _DescriptorCapture:
    def __init__(self, stdout, stderr):
        self.stdout = stdout
        self.stderr = stderr

    def readouterr(self) -> _CaptureResult:
        sys.stdout.flush()
        sys.stderr.flush()
        output = []
        for stream in (self.stdout, self.stderr):
            stream.seek(0)
            text = stream.read().decode("utf-8", errors="replace")
            output.append(text.replace("\r\n", "\n").replace("\r", "\n"))
            stream.seek(0)
            stream.truncate()
        return _CaptureResult(*output)


@contextmanager
def _capture_descriptor(descriptor: int, stream):
    stream.flush()
    with tempfile.TemporaryFile(mode="w+b") as captured:
        original = os.dup(descriptor)
        try:
            os.dup2(captured.fileno(), descriptor)
            try:
                yield captured
            finally:
                try:
                    stream.flush()
                finally:
                    os.dup2(original, descriptor)
        finally:
            os.close(original)


class _MonkeyPatch:
    def __init__(self, stack: ExitStack):
        self._stack = stack

    @contextmanager
    def context(self):
        """Restore changes made in this scope when the context closes."""
        with ExitStack() as stack:
            yield _MonkeyPatch(stack)

    def chdir(self, path: str | Path) -> None:
        previous = Path.cwd()
        os.chdir(path)
        self._stack.callback(os.chdir, previous)

    def setattr(self, target, name, value=_MISSING, *, raising=True):
        if isinstance(target, str):
            if value is not _MISSING:
                raise TypeError(
                    "Dotted attribute patches take a target and replacement"
                )
            patch = mock.patch(target, name, create=not raising)
        else:
            if value is _MISSING:
                raise TypeError(
                    "Object attribute patches take an object, attribute, and replacement"
                )
            patch = mock.patch.object(target, name, value, create=not raising)
        self._stack.enter_context(patch)

    def setenv(self, name: str, value: str, *, prepend: str | None = None):
        previous = os.environ.get(name)
        os.environ[name] = (
            value
            if prepend is None or previous is None
            else f"{value}{prepend}{previous}"
        )
        self._stack.callback(self._restore_env, name, previous)

    def delenv(self, name: str, *, raising: bool = True) -> None:
        """Remove a variable and restore its prior value at scope exit."""
        try:
            previous = os.environ.pop(name)
        except KeyError:
            if raising:
                raise
        else:
            self._stack.callback(self._restore_env, name, previous)

    @staticmethod
    def _restore_env(name: str, previous: str | None):
        if previous is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = previous


@fixture
def tmp_path():
    with tempfile.TemporaryDirectory(prefix="peaches-fixture-") as directory:
        yield Path(directory).resolve()


@fixture
def monkeypatch():
    with ExitStack() as stack:
        yield _MonkeyPatch(stack)


@fixture
def capsys():
    with (
        io.StringIO() as stdout,
        io.StringIO() as stderr,
        redirect_stdout(stdout),
        redirect_stderr(stderr),
    ):
        capture = _TextCapture(stdout, stderr)
        yield capture
        leftover = capture.readouterr()
    sys.stdout.write(leftover.out)
    sys.stderr.write(leftover.err)


@fixture
def capfd():
    with (
        _capture_descriptor(1, sys.stdout) as stdout,
        _capture_descriptor(2, sys.stderr) as stderr,
    ):
        capture = _DescriptorCapture(stdout, stderr)
        yield capture
        leftover = capture.readouterr()
    sys.stdout.write(leftover.out)
    sys.stderr.write(leftover.err)
