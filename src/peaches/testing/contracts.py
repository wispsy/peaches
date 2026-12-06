"""Records shared by the test runner and its worker."""

from dataclasses import dataclass
from typing import Literal

Outcome = Literal[
    "passed", "failure", "error", "skipped", "expected_failure", "unexpected_success"
]


@dataclass(frozen=True)
class TestEvent:
    kind: Literal[
        "run_started",
        "discovered",
        "test_started",
        "test_finished",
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
class _TestRequest:
    directory: str
    top_level_directory: str | None = None
    pattern: str = "test*.py"
    select: tuple[str, ...] = ()
    list_only: bool = False
