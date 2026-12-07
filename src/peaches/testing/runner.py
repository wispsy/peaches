"""Test discovery and execution through a single isolated worker."""

import json
import sys
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import asdict
from pathlib import Path
from time import monotonic
from typing import BinaryIO, get_args

from .._process import ProcessResult, run_process
from ..coverage import LineCoverage
from .contracts import Backend, Outcome, TestEvent, TestReport, _TestRequest

_OUTPUT_LIMIT = 1024 * 1024
_OUTCOMES = frozenset(get_args(Outcome))


def _output(file: BinaryIO) -> tuple[str, bool]:
    file.seek(0)
    data = file.read(_OUTPUT_LIMIT + 1)
    return data[:_OUTPUT_LIMIT].decode("utf-8", errors="replace"), len(
        data
    ) > _OUTPUT_LIMIT


def _event_problem(events: list[TestEvent], list_only: bool) -> str | None:
    if not events or events[-1].kind != "run_finished":
        return "Test worker exited without a completion event"
    if events[0].kind != "run_started":
        return "Test worker exited without a start event"

    pending = set()
    discovered = set()
    current = None
    fixture_blocks = set()
    executing = False
    for event in events[1:-1]:
        identity = event.test_id
        match event.kind:
            case "run_error":
                return event.detail or "Test worker reported an error"
            case "discovered" if (
                identity and identity not in discovered and not executing
            ):
                discovered.add(identity)
                pending.add(identity)
                continue
            case "test_started" if (
                not list_only and current is None and identity in pending
            ):
                executing = True
                current = identity
                continue
            case "test_finished" if current is not None and current == identity:
                if event.outcome in _OUTCOMES:
                    pending.remove(identity)
                    current = None
                    continue
            case "test_blocked" if (
                not list_only and current is None and identity in pending
            ):
                if (event.detail, event.outcome) in fixture_blocks:
                    pending.remove(identity)
                    continue
            case "fixture_finished" if not list_only and current is None and identity:
                if event.outcome in ("error", "skipped"):
                    executing = True
                    fixture_blocks.add((identity, event.outcome))
                    continue
            case "subtest_finished" if current is not None and identity:
                if event.outcome in _OUTCOMES:
                    continue
        return f"Unexpected {event.kind} event for {identity!r}"

    if not discovered:
        return "Test worker reported no discovered tests"
    if not list_only and pending:
        identifiers = ", ".join(sorted(pending))
        return f"Test worker did not account for {len(pending)} discovered tests: {identifiers}"
    return None


def run_tests(
    directory: str | Path = "tests",
    *,
    backend: Backend = "unittest",
    pattern: str = "test*.py",
    top_level_directory: str | Path | None = None,
    select: Iterable[str] | str = (),
    list_only: bool = False,
    timeout: float = 60.0,
    on_event: Callable[[TestEvent], None] | None = None,
    coverage_source: str | Path | None = None,
    coverage_exclude: Iterable[str] = (),
    coverage_exclude_lines: Iterable[str] = (),
    coverage_threads: bool = False,
    coverage_kind: str | None = None,
    coverage_process_scope: str | None = None,
    coverage_minimum: float | None = None,
) -> TestReport:
    """Discover or execute trusted Python tests in a separate interpreter."""
    if backend not in ("unittest", "native"):
        raise ValueError(f"Unknown test backend: {backend!r}")
    start = Path(directory).resolve()
    if not start.is_dir():
        raise ValueError(f"Test directory does not exist: {directory}")
    top = (
        Path(top_level_directory).resolve()
        if top_level_directory is not None
        else start
    )
    if not top.is_dir() or not start.is_relative_to(top):
        raise ValueError(
            "Top-level directory must be an existing ancestor of the test directory"
        )
    selection = (select,) if isinstance(select, str) else tuple(select)
    if not pattern or any(not item for item in selection):
        raise ValueError("Test discovery and selection patterns must be nonempty")
    exclusions = tuple(coverage_exclude)
    line_exclusions = tuple(coverage_exclude_lines)
    if coverage_kind not in (None, "line"):
        raise ValueError(f"Unsupported coverage kind {coverage_kind!r}; use line")
    if coverage_process_scope not in (None, "worker-only"):
        raise ValueError(f"Unsupported coverage process scope {coverage_process_scope!r}; use worker-only")
    if coverage_source is None and (
        coverage_minimum is not None or exclusions or line_exclusions or coverage_threads
        or coverage_kind is not None or coverage_process_scope is not None
    ):
        raise ValueError("Coverage options require a coverage source")
    if coverage_minimum is not None and not 0 <= coverage_minimum <= 100:
        raise ValueError("Coverage minimum must be between 0 and 100")
    if list_only and coverage_source is not None:
        raise ValueError("Line coverage requires test execution")
    source = (
        str(Path(coverage_source).resolve()) if coverage_source is not None else None
    )
    scope = ("joined-threads" if coverage_threads else "main-thread") if source is not None else None
    request = _TestRequest(
        str(start), str(top), pattern, selection, list_only, backend, source, exclusions,
        line_exclusions, coverage_threads,
    )
    events: list[TestEvent] = []
    event_error = None
    partial_event = False
    interrupted = False
    coverage = None
    started = monotonic()
    with tempfile.TemporaryDirectory(prefix="peaches-test-") as temporary:
        root = Path(temporary)
        request_path = root / "request.json"
        request_path.write_text(json.dumps(asdict(request)), encoding="utf-8")
        events_path = root / "events.jsonl"
        events_path.touch()
        with (
            (root / "stdout").open("w+b") as stdout_file,
            (root / "stderr").open("w+b") as stderr_file,
            events_path.open("rb") as event_file,
        ):

            def read_events(notify=True):
                nonlocal event_error, partial_event
                while line := event_file.readline():
                    partial_event = not line.endswith(b"\n")
                    if partial_event:
                        event_file.seek(-len(line), 1)
                        break
                    try:
                        event = TestEvent(**json.loads(line))
                    except (ValueError, TypeError):
                        event_error = "Test worker produced an invalid event"
                        continue
                    if not isinstance(event.kind, str) or any(
                        value is not None and not isinstance(value, str)
                        for value in (event.test_id, event.outcome, event.detail)
                    ):
                        event_error = "Test worker produced an invalid event"
                        continue
                    events.append(event)
                    if notify and on_event is not None:
                        on_event(event)

            try:
                result = run_process(
                    [
                        sys.executable,
                        "-I",
                        "-u",
                        "-X",
                        "utf8",
                        "-m",
                        "peaches.testing.worker",
                        str(request_path),
                        str(events_path),
                    ],
                    cwd=Path.cwd(),
                    stdout=stdout_file,
                    stderr=stderr_file,
                    timeout=timeout,
                    on_poll=read_events,
                )
            except KeyboardInterrupt:
                result = ProcessResult(130)
                interrupted = True
                read_events(notify=False)
            stdout, stdout_truncated = _output(stdout_file)
            stderr, stderr_truncated = _output(stderr_file)

        if interrupted:
            problem = "Test run interrupted"
        elif result.timed_out:
            problem = f"Test worker exceeded the {timeout:g}-second timeout"
        elif result.returncode:
            problem = f"Test worker exited with status {result.returncode}"
        else:
            problem = event_error or (
                "Test worker left an incomplete event"
                if partial_event
                else _event_problem(events, list_only)
            )
        if problem is None and source is not None:
            try:
                coverage = LineCoverage.from_dict(
                    json.loads((root / "coverage.json").read_bytes())
                )
                if coverage.scope != scope:
                    raise ValueError("Worker reported a different coverage thread scope")
            except (OSError, ValueError, KeyError, TypeError):
                coverage = None
                problem = "Test worker did not produce valid line coverage"
    return TestReport(
        events=tuple(events),
        list_only=list_only,
        duration_seconds=monotonic() - started,
        stdout=stdout,
        stderr=stderr,
        stdout_truncated=stdout_truncated,
        stderr_truncated=stderr_truncated,
        problem=problem,
        timed_out=result.timed_out,
        interrupted=interrupted,
        coverage=coverage,
        coverage_minimum=coverage_minimum,
        coverage_scope=scope,
    )
