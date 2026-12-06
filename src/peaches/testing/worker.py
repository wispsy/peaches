"""Worker entry point for standard-library unittest discovery and execution."""

import json
import sys
import traceback
import unittest
from collections.abc import Callable, Iterator
from dataclasses import asdict
from fnmatch import fnmatchcase
from pathlib import Path
from time import monotonic

from .contracts import Outcome, TestEvent, _TestRequest
from .native import _collect_native, _FunctionCase

_OUTCOME_PRIORITY = {
    "passed": 0,
    "skipped": 1,
    "expected_failure": 2,
    "unexpected_success": 3,
    "failure": 4,
    "error": 5,
}


def _cases(suite: unittest.TestSuite) -> Iterator[unittest.TestCase]:
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _cases(item)
        else:
            yield item


class _RecordingResult(unittest.TestResult):
    def __init__(self, emit: Callable[[TestEvent], None]):
        super().__init__()
        self.emit = emit
        self.current = None

    def startTest(self, test):
        super().startTest(test)
        self.current = test
        self.started = monotonic()
        self.outcome = "passed"
        self.detail = None
        self.passing_subtest = False
        self.skipped_subtest = False
        self.emit(TestEvent("test_started", test.id()))

    def stopTest(self, test):
        if (
            self.outcome == "passed"
            and self.skipped_subtest
            and not self.passing_subtest
        ):
            self.outcome = "skipped"
        self.emit(
            TestEvent(
                "test_finished",
                test.id(),
                self.outcome,
                self.detail,
                monotonic() - self.started,
            )
        )
        self.current = None
        super().stopTest(test)

    def _record(self, test, outcome: Outcome, detail: str | None = None):
        if test is not self.current:
            self.emit(TestEvent("fixture_finished", test.id(), outcome, detail))
        elif _OUTCOME_PRIORITY[outcome] >= _OUTCOME_PRIORITY[self.outcome]:
            self.outcome = outcome
            self.detail = detail

    def addError(self, test, err):
        super().addError(test, err)
        self._record(test, "error", self.errors[-1][1])

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._record(test, "failure", self.failures[-1][1])

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        if (
            self.current is not None
            and getattr(test, "test_case", None) is self.current
        ):
            self.skipped_subtest = True
            self.emit(TestEvent("subtest_finished", test.id(), "skipped", reason))
        else:
            self._record(test, "skipped", reason)

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self._record(test, "expected_failure", self.expectedFailures[-1][1])

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self._record(test, "unexpected_success")

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is None:
            self.passing_subtest = True
            self.emit(TestEvent("subtest_finished", subtest.id(), "passed"))
        else:
            failures = issubclass(err[0], test.failureException)
            outcome = "failure" if failures else "error"
            detail = (self.failures if failures else self.errors)[-1][1]
            self.emit(TestEvent("subtest_finished", subtest.id(), outcome, detail))
            self._record(test, outcome)


def _run(request: _TestRequest, emit: Callable[[TestEvent], None]):
    if request.backend == "native":
        suite = _collect_native(
            request.directory,
            request.top_level_directory or request.directory,
            request.pattern,
        )
    else:
        loader = unittest.TestLoader()
        suite = loader.discover(
            request.directory,
            pattern=request.pattern,
            top_level_dir=request.top_level_directory,
        )
        if loader.errors:
            emit(TestEvent("run_error", detail="\n".join(loader.errors)))
            return

    selected = [
        case
        for case in _cases(suite)
        if not request.select
        or any(
            case.id() == pattern or fnmatchcase(case.id(), pattern)
            for pattern in request.select
        )
    ]
    for case in selected:
        emit(TestEvent("discovered", case.id()))
    if not selected:
        emit(
            TestEvent(
                "run_error",
                detail="No tests matched the discovery and selection options",
            )
        )
    elif not request.list_only:
        for case in selected:
            if isinstance(case, _FunctionCase):
                case.prepare()
        result = _RecordingResult(emit)
        (unittest.TestSuite(selected) if request.select else suite).run(result)


def main():
    request_path, events_path = map(Path, sys.argv[1:])
    request = _TestRequest(**json.loads(request_path.read_bytes()))
    sys.path.insert(0, str(Path.cwd()))
    with events_path.open("w", encoding="utf-8", newline="\n") as events:

        def emit(event: TestEvent):
            events.write(json.dumps(asdict(event)) + "\n")
            events.flush()

        emit(TestEvent("run_started"))
        try:
            _run(request, emit)
        except (Exception, SystemExit):  # noqa: BLE001 - discovery executes project code
            emit(TestEvent("run_error", detail=traceback.format_exc()))
        emit(TestEvent("run_finished"))


if __name__ == "__main__":
    main()
