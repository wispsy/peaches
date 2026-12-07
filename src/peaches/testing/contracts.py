"""Records shared by the test runner and its worker."""

from dataclasses import asdict, dataclass
from typing import Literal

from ..coverage import LineCoverage

Outcome = Literal[
    "passed", "failure", "error", "skipped", "expected_failure", "unexpected_success"
]
Backend = Literal["unittest", "native"]
_UNSUCCESSFUL = frozenset({"failure", "error", "unexpected_success"})


@dataclass(frozen=True)
class TestEvent:
    kind: Literal[
        "run_started",
        "discovered",
        "test_started",
        "test_finished",
        "test_blocked",
        "subtest_finished",
        "fixture_finished",
        "run_error",
        "run_finished",
    ]
    test_id: str | None = None
    outcome: Outcome | None = None
    detail: str | None = None
    duration_seconds: float | None = None


@dataclass(frozen=True)
class TestReport:
    events: tuple[TestEvent, ...]
    list_only: bool
    duration_seconds: float
    stdout: str = ""
    stderr: str = ""
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    problem: str | None = None
    timed_out: bool = False
    interrupted: bool = False
    coverage: LineCoverage | None = None
    coverage_minimum: float | None = None
    coverage_scope: str | None = None

    @property
    def test_ids(self) -> tuple[str, ...]:
        return tuple(
            event.test_id
            for event in self.events
            if event.kind == "discovered" and event.test_id is not None
        )

    @property
    def counts(self) -> dict[Outcome, int]:
        """Count completed tests by outcome, including parent results for subtests."""
        counts: dict[Outcome, int] = {
            "passed": 0,
            "failure": 0,
            "error": 0,
            "skipped": 0,
            "expected_failure": 0,
            "unexpected_success": 0,
        }
        for event in self.events:
            if event.kind == "test_finished" and event.outcome is not None:
                counts[event.outcome] += 1
        return counts

    @property
    def blocked_test_ids(self) -> tuple[str, ...]:
        """Tests that could not start because a module or class fixture stopped them."""
        return tuple(
            event.test_id
            for event in self.events
            if event.kind == "test_blocked" and event.test_id is not None
        )

    @property
    def exit_code(self) -> int:
        if self.interrupted:
            return 130
        if self.problem is not None:
            return 2
        return int(
            any(event.outcome in _UNSUCCESSFUL for event in self.events)
            or (
                self.coverage_minimum is not None
                and (
                    self.coverage is None
                    or self.coverage.percent < self.coverage_minimum
                )
            )
        )

    @property
    def incomplete_test_ids(self) -> tuple[str, ...]:
        if self.list_only:
            return ()
        terminal = {
            event.test_id
            for event in self.events
            if event.kind in {"test_finished", "test_blocked"}
        }
        return tuple(test_id for test_id in self.test_ids if test_id not in terminal)

    @property
    def passed(self) -> bool:
        return self.exit_code == 0

    def to_dict(self, *, include_events: bool = True) -> dict:
        """Serialize the schema-1 test report."""
        payload = {
            "schema": 1,
            "passed": self.passed,
            "exit_code": self.exit_code,
            "list_only": self.list_only,
            "test_ids": self.test_ids,
            "counts": self.counts,
            "blocked_test_ids": self.blocked_test_ids,
            "incomplete_test_ids": self.incomplete_test_ids,
            "duration_seconds": self.duration_seconds,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "stdout_truncated": self.stdout_truncated,
            "stderr_truncated": self.stderr_truncated,
            "problem": self.problem,
            "timed_out": self.timed_out,
            "interrupted": self.interrupted,
        }
        if self.coverage is not None:
            payload["coverage"] = self.coverage.to_dict()
        if self.coverage_scope is not None:
            payload["coverage_status"] = {
                "kind": "line",
                "process_scope": "worker-only",
                "thread_scope": self.coverage_scope,
                "state": (
                    "complete" if self.coverage is not None else
                    "interrupted" if self.interrupted else "incomplete"
                ),
                "detail": self.problem if self.coverage is None else None,
            }
        if self.coverage_minimum is not None:
            payload["coverage_minimum"] = self.coverage_minimum
        if include_events:
            payload["events"] = tuple(asdict(event) for event in self.events)
        return payload


@dataclass(frozen=True)
class _TestRequest:
    directory: str
    top_level_directory: str | None = None
    pattern: str = "test*.py"
    select: tuple[str, ...] = ()
    list_only: bool = False
    backend: Backend = "unittest"
    coverage_source: str | None = None
    coverage_exclude: tuple[str, ...] = ()
    coverage_exclude_lines: tuple[str, ...] = ()
    coverage_threads: bool = False
