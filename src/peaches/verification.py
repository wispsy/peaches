"""Run a project's configured verification stages and collect their evidence."""

from collections.abc import Iterator
from dataclasses import asdict, dataclass, replace
from math import isfinite
from pathlib import Path
from time import monotonic
from typing import Literal

from .advice import BUILTIN_ADVISORIES, advice_report, advise_file
from .analysis import AnalysisSession, SourceContext
from .checker import ProjectReport, file_report
from .discovery import select_sources
from .graph import graph_from_files
from .policy import _policy, evaluate_architecture
from .python_versions import PythonVersionAdvice
from .rules import LintPolicy, lint_file
from .testing import run_tests


@dataclass(frozen=True)
class VerificationStage:
    name: str
    outcome: Literal["passed", "failed", "advisory", "incomplete"]
    duration_seconds: float
    evidence: dict
    exit_code: int = 0


@dataclass(frozen=True)
class VerificationReport:
    stages: tuple[VerificationStage, ...]
    duration_seconds: float

    @property
    def passed(self) -> bool:
        return self.exit_code == 0

    @property
    def exit_code(self) -> int:
        return max((stage.exit_code for stage in self.stages), default=0)

    def to_dict(self) -> dict:
        """Serialize the schema-1 verification report."""
        return {
            "schema": 1,
            "passed": self.passed,
            "exit_code": self.exit_code,
            "duration_seconds": self.duration_seconds,
            "stages": [asdict(stage) for stage in self.stages],
        }


def verify(*, config: str | Path | None = None) -> VerificationReport:
    """Verify a project using its source settings and [tool.peaches.verify]."""
    started = monotonic()
    selection = select_sources(None, config=config)
    settings = selection.settings.get("verify", {})
    if not isinstance(settings, dict):
        raise ValueError("Expected a [tool.peaches.verify] table")
    unknown = settings.keys() - {"syntax", "lint", "architecture", "advice", "tests", "coverage"}
    if unknown:
        raise ValueError(f"Unknown verify setting: {', '.join(sorted(unknown))}")
    syntax = settings.get("syntax", True)
    architecture = settings.get("architecture", False)
    advice = settings.get("advice", False)
    lint = settings.get("lint", False)
    for name, value in (("syntax", syntax), ("architecture", architecture), ("advice", advice)):
        if type(value) is not bool:
            raise ValueError(f"Expected verify.{name} to be a boolean")
    if lint is not False and not isinstance(lint, str):
        raise ValueError("Expected verify.lint to be false or a versioned lint profile")
    test_options = _test_options(settings, selection.config_path.parent)
    if not any((syntax, lint is not False, architecture, advice, test_options is not None)):
        raise ValueError("Expected at least one enabled verification stage")
    lint_policy = (
        LintPolicy.from_selection(selection, None, lint) if lint is not False else None
    )
    architecture_policy = _policy(selection.settings) if architecture else None
    versions = PythonVersionAdvice.from_selection(selection) if advice else None

    syntax_files = []
    lint_files = []
    advice_files = []
    durations = dict.fromkeys(("syntax", "lint", "architecture", "advice"), 0.0)
    file_count = 0

    def target(path: Path) -> int | None:
        if lint_policy is None:
            return selection.feature_version
        return lint_policy.target_for(path, selection.feature_version)

    def analysed_files() -> Iterator[SourceContext]:
        nonlocal file_count
        source_started = monotonic()
        for file in AnalysisSession(selection, target).files():
            file_count += 1
            if syntax:
                syntax_files.append(file_report(file))
                durations["syntax"] += monotonic() - source_started
            if lint_policy is not None:
                stage_started = monotonic()
                lint_files.append(lint_file(file, lint_policy))
                durations["lint"] += monotonic() - stage_started
            if advice:
                stage_started = monotonic()
                advice_files.append(advise_file(file, BUILTIN_ADVISORIES, versions))
                durations["advice"] += monotonic() - stage_started
            yield file
            source_started = monotonic()

    files = analysed_files()
    architecture_report = None
    if architecture_policy is not None:
        stage_started = monotonic()
        graph = graph_from_files(files, selection.roots)
        architecture_report = evaluate_architecture(graph, architecture_policy)
        durations["architecture"] = max(
            0.0, monotonic() - stage_started - sum(durations.values())
        )
    elif syntax or lint_policy is not None or advice:
        for _ in files:
            pass
    if not file_count and (syntax or lint_policy is not None or architecture or advice):
        raise ValueError("Verification selected no Python files")

    reports = {}
    if syntax:
        reports["syntax"] = ProjectReport(tuple(syntax_files))
    if lint_policy is not None:
        reports["lint"] = ProjectReport(tuple(lint_files))
    if architecture_report is not None:
        reports["architecture"] = architecture_report
    if advice:
        stage_started = monotonic()
        reports["advice"] = advice_report(advice_files, versions)
        durations["advice"] += monotonic() - stage_started
    stages = tuple(
        VerificationStage(
            name,
            "advisory" if name == "advice" else "passed" if report.passed else "failed",
            durations[name],
            report.to_dict(),
            int(name != "advice" and not report.passed),
        )
        for name, report in reports.items()
    )
    if test_options is not None:
        stages += _verify_tests(test_options)
    return VerificationReport(stages, monotonic() - started)


def _stage_settings(settings: dict, name: str, keys: set[str]) -> dict | None:
    value = settings.get(name, False)
    if value is False:
        return None
    if value is True:
        return {}
    if not isinstance(value, dict) or value.keys() - keys:
        raise ValueError(f"Invalid verify.{name} settings")
    return value


def _configured_path(root: Path, value: object, setting: str) -> Path:
    if not isinstance(value, str) or not value:
        raise ValueError(f"Expected {setting} to be a directory path")
    return root / value


def _test_options(settings: dict, root: Path) -> dict | None:
    tests = _stage_settings(settings, "tests", {"directory", "backend", "pattern", "timeout"})
    coverage = _stage_settings(settings, "coverage", {"source", "minimum"})
    if tests is None:
        if coverage is not None:
            raise ValueError("verify.coverage requires verify.tests")
        return None
    backend = tests.get("backend", "unittest")
    pattern = tests.get("pattern", "test*.py")
    timeout = tests.get("timeout", 60)
    if backend not in ("unittest", "native"):
        raise ValueError("Expected verify.tests.backend to be unittest or native")
    if not isinstance(pattern, str) or not pattern:
        raise ValueError("Expected verify.tests.pattern to be a nonempty glob")
    if type(timeout) not in (float, int) or timeout <= 0 or not isfinite(timeout):
        raise ValueError("Expected verify.tests.timeout to be a finite positive number")
    options = {
        "directory": _configured_path(root, tests.get("directory", "tests"), "verify.tests.directory"),
        "backend": backend,
        "pattern": pattern,
        "timeout": timeout,
    }
    if coverage is not None:
        minimum = coverage.get("minimum")
        if minimum is not None and (type(minimum) not in (float, int) or not 0 <= minimum <= 100):
            raise ValueError("Expected verify.coverage.minimum to be between 0 and 100")
        source = _configured_path(root, coverage.get("source", "src"), "verify.coverage.source")
        if not source.is_dir():
            raise ValueError(f"Coverage source is not a directory: {source}")
        options.update(coverage_source=source, coverage_minimum=minimum)
    return options


def _verify_tests(options: dict) -> tuple[VerificationStage, ...]:
    report = run_tests(**options)
    tests = replace(report, coverage=None, coverage_minimum=None, coverage_scope=None)
    test_exit = tests.exit_code
    outcome = "incomplete" if test_exit in (2, 130) else "failed" if test_exit else "passed"
    stages = (VerificationStage("tests", outcome, tests.duration_seconds, tests.to_dict(), test_exit),)
    if report.coverage_scope is None:
        return stages

    evidence = report.to_dict(include_events=False)
    coverage_evidence = {
        "status": evidence["coverage_status"],
        "duration_includes_tests": True,
    }
    if report.coverage_minimum is not None:
        coverage_evidence["minimum"] = report.coverage_minimum
    if report.coverage is None:
        coverage_stage = VerificationStage(
            "coverage", "incomplete", tests.duration_seconds, coverage_evidence,
            130 if report.interrupted else 2,
        )
    else:
        coverage_evidence["measurement"] = evidence["coverage"]
        passed = report.coverage_minimum is None or report.coverage.percent >= report.coverage_minimum
        coverage_stage = VerificationStage(
            "coverage", "passed" if passed else "failed", tests.duration_seconds,
            coverage_evidence, int(not passed),
        )
    return (*stages, coverage_stage)
