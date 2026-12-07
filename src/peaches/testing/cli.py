"""Command-line argument handling and reporting for unittest execution."""

import argparse
import json
import sys
from dataclasses import asdict

from .contracts import _UNSUCCESSFUL, TestEvent, TestReport
from .runner import run_tests


def configure_test_command(command: argparse.ArgumentParser) -> None:
    command.add_argument("directory", nargs="?", default="tests", help="Test directory")
    command.add_argument(
        "--backend", choices=("unittest", "native"), default="unittest"
    )
    command.add_argument(
        "-p", "--pattern", default="test*.py", help="Discovery filename glob"
    )
    command.add_argument(
        "-t", "--top-level-directory", help="Import root for package discovery"
    )
    command.add_argument(
        "--select", action="append", default=[], help="Test ID glob, repeatable"
    )
    command.add_argument("--list", action="store_true", help="List discovered test IDs")
    command.add_argument(
        "--timeout", type=float, default=60.0, help="Worker timeout in seconds"
    )
    command.add_argument(
        "--coverage-source", help="Source directory for worker line coverage"
    )
    command.add_argument("--coverage-kind", help="Measurement kind (line)")
    command.add_argument("--coverage-process-scope", help="Process selection (worker-only)")
    command.add_argument(
        "--coverage-exclude", action="append", default=[], help="Coverage path glob"
    )
    command.add_argument(
        "--coverage-exclude-line", action="append", default=[], help="Coverage line exclusion regex"
    )
    command.add_argument(
        "--coverage-threads", action="store_true", help="Include Python threads joined by the test suite"
    )
    command.add_argument(
        "--coverage-minimum", type=float, help="Minimum line percentage"
    )
    output = command.add_mutually_exclusive_group()
    output.add_argument(
        "--json", action="store_true", help="Emit the schema-1 test report"
    )
    output.add_argument(
        "--events", action="store_true", help="Stream schema-1 JSON Lines events"
    )


def _json_line(payload: dict, *, flush: bool = False):
    sys.stdout.buffer.write((json.dumps(payload) + "\n").encode("utf-8"))
    if flush:
        sys.stdout.buffer.flush()


def _event(event: TestEvent):
    _json_line({"schema": 1, **asdict(event)}, flush=True)


def _print_report(report: TestReport):
    for output, truncated, stream in (
        (report.stdout, report.stdout_truncated, sys.stdout),
        (report.stderr, report.stderr_truncated, sys.stderr),
    ):
        if output:
            stream.buffer.write(output.encode("utf-8"))
            if not output.endswith("\n"):
                stream.buffer.write(b"\n")
            stream.buffer.flush()
        if truncated:
            print("[output truncated]", file=stream)
    if report.problem is not None:
        print(report.problem, file=sys.stderr)
        if report.incomplete_test_ids:
            print(
                f"Incomplete tests: {len(report.incomplete_test_ids)}", file=sys.stderr
            )
    elif report.list_only:
        for test_id in report.test_ids:
            print(test_id)
    else:
        for event in report.events:
            if event.outcome in _UNSUCCESSFUL:
                print(f"{event.outcome}: {event.test_id}", file=sys.stderr)
                if event.detail:
                    print(event.detail.rstrip(), file=sys.stderr)
        counts = report.counts
        totals = {**counts, "blocked by fixtures": len(report.blocked_test_ids)}
        outcomes = ", ".join(
            f"{count} {outcome}" for outcome, count in totals.items() if count
        )
        summary = f" ({outcomes})" if outcomes else ""
        verdict = "OK" if report.passed else "FAILED"
        print(f"Ran {sum(counts.values())} tests{summary}. {verdict}")
        if report.coverage is not None:
            coverage = report.coverage
            print(
                f"Line coverage {coverage.percent:.2f}% ({coverage.covered}/{coverage.statements})"
            )
            if (
                report.coverage_minimum is not None
                and coverage.percent < report.coverage_minimum
            ):
                print(
                    f"Required line coverage {report.coverage_minimum:g}%",
                    file=sys.stderr,
                )


def run_test_command(args: argparse.Namespace) -> int:
    try:
        report = run_tests(
            args.directory,
            backend=args.backend,
            pattern=args.pattern,
            top_level_directory=args.top_level_directory,
            select=args.select,
            list_only=args.list,
            timeout=args.timeout,
            coverage_source=args.coverage_source,
            coverage_kind=args.coverage_kind,
            coverage_process_scope=args.coverage_process_scope,
            coverage_exclude=args.coverage_exclude,
            coverage_exclude_lines=args.coverage_exclude_line,
            coverage_threads=args.coverage_threads,
            coverage_minimum=args.coverage_minimum,
            on_event=_event if args.events else None,
        )
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Test run interrupted", file=sys.stderr)
        return 130
    if args.events:
        _json_line(
            {"kind": "report", **report.to_dict(include_events=False)}, flush=True
        )
    elif args.json:
        _json_line(report.to_dict())
    else:
        _print_report(report)
    return report.exit_code
