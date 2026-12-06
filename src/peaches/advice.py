"""Opt-in source analysis for conditional implementation advice."""

import ast
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path

from .analysis import (
    _ANALYSIS_CODE,
    Analysis,
    AnalysisSession,
    SourceContext,
    _analysis_requirements,
    _AnalysisContext,
)
from .assessment import (
    Alternative,
    Assessment,
    Assumption,
    Certainty,
    Claim,
    Evidence,
    Observation,
    Recommendation,
)
from .diagnostics import Diagnostic
from .discovery import select_sources


class AdvisoryError(RuntimeError):
    """A trusted advisory could not be evaluated."""


@dataclass(frozen=True)
class AdvisoryContext(_AnalysisContext):
    """Source facts available to a trusted advisory evaluator."""

    _consumer = "Advisory"
    _error_type = AdvisoryError


@dataclass(frozen=True)
class Advisory:
    code: str
    evaluate: Callable[[AdvisoryContext], Iterable[Assessment]]
    requires: frozenset[Analysis] = frozenset()

    def __post_init__(self):
        if not _ANALYSIS_CODE.fullmatch(self.code):
            raise ValueError(f"Invalid advisory identifier: {self.code!r}")
        if not callable(self.evaluate):
            raise TypeError(f"Expected a callable for advisory {self.code}")
        object.__setattr__(
            self,
            "requires",
            _analysis_requirements(self.requires, f"advisory {self.code}"),
        )


@dataclass(frozen=True)
class FileAdvice:
    path: str
    diagnostics: tuple[Diagnostic, ...]
    assessments: tuple[Assessment, ...]


@dataclass(frozen=True)
class AdviceReport:
    files: tuple[FileAdvice, ...]

    @property
    def passed(self) -> bool:
        return all(
            diagnostic.severity != "error"
            for file in self.files
            for diagnostic in file.diagnostics
        )

    def to_dict(self, *, schema: int = 1) -> dict:
        """Serialize the versioned advice report."""
        if schema != 1:
            raise ValueError(f"Unsupported advice report schema: {schema}")
        return {"schema": schema, "passed": self.passed, "files": asdict(self)["files"]}


def advise(
    paths: Iterable[str | Path] | str | Path | None = None,
    *,
    advisories: Iterable[Advisory] | None = None,
    feature_version: int | None = None,
    source_roots: Iterable[str | Path] | None = None,
    exclude: Iterable[str] | None = None,
    config: str | Path | None = None,
) -> AdviceReport:
    """Return evidence and conditional alternatives without executing source."""
    selected = tuple(
        sorted(
            BUILTIN_ADVISORIES if advisories is None else advisories,
            key=lambda item: item.code,
        )
    )
    if len({item.code for item in selected}) != len(selected):
        raise ValueError("Duplicate advisory identifiers")
    selection = select_sources(
        paths,
        source_roots=source_roots,
        exclude=exclude,
        feature_version=feature_version,
        config=config,
    )
    return AdviceReport(
        tuple(
            FileAdvice(
                file.path,
                file.diagnostics,
                tuple(
                    sorted(
                        _evaluate_advisories(file, selected),
                        key=lambda item: item.observation.span.start,
                    )
                ),
            )
            for file in AnalysisSession(selection).files()
        )
    )


def _evaluate_advisories(
    file: SourceContext, advisories: tuple[Advisory, ...]
) -> Iterator[Assessment]:
    if file.diagnostics:
        return
    for advisory in advisories:
        try:
            context = AdvisoryContext(file, advisory.requires)
            for assessment in advisory.evaluate(context):
                if (
                    not isinstance(assessment, Assessment)
                    or assessment.code != advisory.code
                ):
                    raise ValueError(
                        f"Expected an Assessment with code {advisory.code}"
                    )
                span = assessment.observation.span
                if span.start > span.end or any(
                    file.position(point.line, point.byte_column) != point
                    for point in (span.start, span.end)
                ):
                    raise ValueError("Observation span lies outside the source")
                yield assessment
        except Exception as error:
            raise AdvisoryError(
                f"{advisory.code} failed on {file.path}: {error}"
            ) from error


def _assess(context: AdvisoryContext) -> Iterator[Assessment]:
    file = context._source
    tree = file._session_tree
    assert tree is not None
    for node in ast.walk(tree):
        if not isinstance(node, ast.For) or not isinstance(node.iter, ast.ListComp):
            continue
        if any(
            isinstance(part, ast.Await)
            or (isinstance(part, ast.comprehension) and part.is_async)
            for part in ast.walk(node.iter)
        ):
            continue
        yield _eager_loop(file, node)


def _eager_loop(file: SourceContext, loop: ast.For) -> Assessment:
    span = file.span(loop.iter)
    return Assessment(
        "PCH201",
        Observation("This for loop iterates over a list comprehension.", span),
        evidence=(
            Evidence("list", "The iterable expression constructs a list.", span),
            Evidence("loop", "The loop consumes the list directly.", file.span(loop)),
        ),
        assumptions=(
            Assumption(
                "order",
                "Moving item production between loop iterations preserves required behavior.",
            ),
            Assumption(
                "early-exit",
                "Skipping unconsumed work after an early exit is acceptable.",
            ),
            Assumption(
                "retention",
                "The workload benefits from avoiding list storage and the consumer retains few items.",
            ),
        ),
        consequences=(
            Claim(
                "The list is built before the loop body runs and stores a reference for each produced item.",
                Certainty.ESTABLISHED,
                ("list", "loop"),
            ),
        ),
        alternatives=(
            Alternative(
                "generator",
                "Use a generator expression as the loop iterable.",
                advantages=(
                    Claim(
                        "Producing items on demand can reduce peak memory.",
                        Certainty.INFERRED,
                        ("list", "loop"),
                        ("retention",),
                    ),
                ),
                disadvantages=(
                    Claim(
                        "The effect on runtime is workload-dependent and has not been measured.",
                        Certainty.UNKNOWN,
                    ),
                ),
                preconditions=("order", "early-exit", "retention"),
                risks=(
                    Claim(
                        "Loop side effects can interleave with item production. An exception may arrive after the loop has already processed some items.",
                        Certainty.INFERRED,
                        ("list", "loop"),
                    ),
                    Claim(
                        "A break or other early exit can leave later items unevaluated.",
                        Certainty.INFERRED,
                        ("list", "loop"),
                    ),
                ),
            ),
        ),
        recommendation=Recommendation(
            "Consider a generator expression after checking evaluation order and early exits.",
            "generator",
            ("order", "early-exit", "retention"),
        ),
    )


BUILTIN_ADVISORIES = (Advisory("PCH201", _assess, requires=frozenset({"tree"})),)
