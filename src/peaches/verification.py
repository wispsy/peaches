"""Run a project's configured verification stages and collect their evidence."""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Literal

from .advice import BUILTIN_ADVISORIES, AdviceReport, advise_file
from .analysis import AnalysisSession, SourceContext
from .checker import ProjectReport, file_report
from .discovery import select_sources
from .graph import graph_from_files
from .policy import _policy, evaluate_architecture
from .rules import LintPolicy, lint_file


@dataclass(frozen=True)
class VerificationStage:
    name: str
    outcome: Literal["passed", "failed", "advisory"]
    duration_seconds: float
    evidence: dict


@dataclass(frozen=True)
class VerificationReport:
    stages: tuple[VerificationStage, ...]
    duration_seconds: float

    @property
    def passed(self) -> bool:
        return all(stage.outcome != "failed" for stage in self.stages)

    def to_dict(self) -> dict:
        """Serialize the schema-1 verification report."""
        return {
            "schema": 1,
            "passed": self.passed,
            "duration_seconds": self.duration_seconds,
            "stages": [vars(stage).copy() for stage in self.stages],
        }


def verify(*, config: str | Path | None = None) -> VerificationReport:
    """Verify a project using its source settings and [tool.peaches.verify]."""
    started = monotonic()
    selection = select_sources(None, config=config)
    settings = selection.settings.get("verify", {})
    if not isinstance(settings, dict):
        raise ValueError("Expected a [tool.peaches.verify] table")
    unknown = settings.keys() - {"syntax", "lint", "architecture", "advice"}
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
    if not any((syntax, lint is not False, architecture, advice)):
        raise ValueError("Expected at least one enabled verification stage")
    lint_policy = (
        LintPolicy.from_selection(selection, None, lint) if lint is not False else None
    )
    architecture_policy = _policy(selection.settings) if architecture else None

    syntax_files = []
    lint_files = []
    advice_files = []
    durations = dict.fromkeys(("syntax", "lint", "architecture", "advice"), 0.0)
    file_count = 0

    def analysed_files() -> Iterator[SourceContext]:
        nonlocal file_count
        source_started = monotonic()
        for file in AnalysisSession(selection).files():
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
                advice_files.append(advise_file(file, BUILTIN_ADVISORIES))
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
    else:
        for _ in files:
            pass
    if not file_count:
        raise ValueError("Verification selected no Python files")

    reports = {}
    if syntax:
        reports["syntax"] = ProjectReport(tuple(syntax_files))
    if lint_policy is not None:
        reports["lint"] = ProjectReport(tuple(lint_files))
    if architecture_report is not None:
        reports["architecture"] = architecture_report
    if advice:
        reports["advice"] = AdviceReport(tuple(advice_files))
    stages = tuple(
        VerificationStage(
            name,
            "advisory" if name == "advice" else "passed" if report.passed else "failed",
            durations[name],
            report.to_dict(),
        )
        for name, report in reports.items()
    )
    return VerificationReport(stages, monotonic() - started)
