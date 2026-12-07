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
    references = None
    for node in ast.walk(tree):
        if not isinstance(node, ast.For) or not isinstance(node.iter, ast.ListComp):
            continue
        if any(
            isinstance(part, ast.Await)
            or (isinstance(part, ast.comprehension) and part.is_async)
            for part in ast.walk(node.iter)
        ):
            continue
        if references is None:
            index = context.bindings
            declared = {(item.scope, item.name) for item in index.bindings}
            references = {
                item.span: (item.owner, item.name)
                for item in index.references
                if (item.owner, item.name) in declared
            }
        yield _eager_loop(file, node, references)


def _body_nodes(
    node: ast.AST, *, nested_loop: bool = False
) -> Iterator[tuple[ast.AST, bool]]:
    yield node, nested_loop
    if isinstance(
        node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
    ):
        return
    inner_loop = isinstance(node, (ast.For, ast.AsyncFor, ast.While))
    for field, value in ast.iter_fields(node):
        in_loop = nested_loop or (inner_loop and field == "body")
        if isinstance(value, ast.AST):
            yield from _body_nodes(value, nested_loop=in_loop)
        elif isinstance(value, list):
            for child in value:
                if isinstance(child, ast.AST):
                    yield from _body_nodes(child, nested_loop=in_loop)


def _loop_evidence(
    file: SourceContext, loop: ast.For, comprehension: ast.ListComp, references: dict
) -> Iterator[Evidence]:
    body = [item for stmt in loop.body for item in _body_nodes(stmt)]
    for kind, statement in (
        (ast.Break, "This break can exit the loop before it consumes all items."),
        (
            ast.Return,
            "This return can end the function before the loop consumes all items.",
        ),
        (
            ast.Raise,
            "This raise can end iteration if the exception propagates outside the loop.",
        ),
    ):
        node = next(
            (
                node
                for node, nested in body
                if isinstance(node, kind) and (kind is not ast.Break or not nested)
            ),
            None,
        )
        if node is not None:
            yield Evidence(kind.__name__.lower(), statement, file.span(node))

    call = next(
        (node for node in ast.walk(comprehension) if isinstance(node, ast.Call)), None
    )
    if call is not None:
        yield Evidence(
            "producer-call",
            "The comprehension contains a call. Its effects and exceptions require review.",
            file.span(call),
        )

    first_iterable = comprehension.generators[0].iter
    input_bindings = {
        references[file.span(node)]
        for node in ast.walk(first_iterable)
        if isinstance(node, ast.Name)
        and isinstance(node.ctx, ast.Load)
        and file.span(node) in references
    }
    shared_name = next(
        (
            node
            for node, _ in body
            if isinstance(node, ast.Name)
            and isinstance(node.ctx, ast.Load)
            and references.get(file.span(node)) in input_bindings
        ),
        None,
    )
    if shared_name is not None:
        yield Evidence(
            "shared-name",
            f"The first input and loop body read the same lexical binding {shared_name.id!r}. "
            "Check whether the body changes state used by the input.",
            file.span(shared_name),
        )

    if (
        len(comprehension.generators) == 1
        and isinstance(first_iterable, ast.Tuple)
        and not any(isinstance(item, ast.Starred) for item in first_iterable.elts)
    ):
        yield Evidence(
            "literal-bound",
            f"The tuple input caps the number of produced items at {len(first_iterable.elts)}.",
            file.span(first_iterable),
        )

    if isinstance(loop.target, ast.Name):
        retention_call = next(
            (
                node
                for node, _ in body
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"append", "add"}
                and len(node.args) == 1
                and isinstance(node.args[0], ast.Name)
                and node.args[0].id == loop.target.id
            ),
            None,
        )
        if retention_call is not None:
            yield Evidence(
                "retention-call",
                "An append or add call takes a name matching the loop target. Check whether it retains produced items.",
                file.span(retention_call),
            )


def _eager_loop(file: SourceContext, loop: ast.For, references: dict) -> Assessment:
    comprehension = loop.iter
    assert isinstance(comprehension, ast.ListComp)
    span = file.span(comprehension)
    details = tuple(_loop_evidence(file, loop, comprehension, references))
    recommendation = Recommendation(
        "Consider a generator expression after checking evaluation order and early exits.",
        "generator",
        ("order", "early-exit", "retention"),
    )
    if any(item.id in {"break", "return"} for item in details):
        recommendation = Recommendation(
            "Keep eager evaluation if every item must be produced even when the loop exits early.",
            "eager",
            ("eager-required",),
        )
    return Assessment(
        "PCH201",
        Observation("This for loop iterates over a list comprehension.", span),
        evidence=(
            Evidence("list", "The iterable expression constructs a list.", span),
            Evidence("loop", "The loop consumes the list directly.", file.span(loop)),
            *details,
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
            Assumption(
                "eager-required",
                "Item production must finish before consumption, even if the loop exits early.",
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
            Alternative(
                "eager",
                "Keep the list comprehension.",
                advantages=(
                    Claim(
                        "All items are produced before the first loop iteration if construction succeeds.",
                        Certainty.ESTABLISHED,
                        ("list", "loop"),
                    ),
                ),
                disadvantages=(
                    Claim(
                        "The list stores references to all produced items before consumption starts.",
                        Certainty.ESTABLISHED,
                        ("list", "loop"),
                    ),
                ),
            ),
        ),
        recommendation=recommendation,
    )


BUILTIN_ADVISORIES = (
    Advisory("PCH201", _assess, requires=frozenset({"tree", "bindings"})),
)
