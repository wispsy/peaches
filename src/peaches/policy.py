"""Evaluate configured dependency boundaries and static import cycles."""

from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from .analysis import AnalysisSession
from .checker import ProjectReport
from .diagnostics import Diagnostic, RelatedLocation, Severity
from .discovery import select_sources
from .graph import ImportEdge, ImportGraph, Module, graph_from_session


def _valid_module(name: object) -> bool:
    return isinstance(name, str) and all(
        part.isidentifier() for part in name.split(".")
    )


@dataclass(frozen=True)
class Boundary:
    source: str
    target: str

    def __post_init__(self):
        if not _valid_module(self.source) or not _valid_module(self.target):
            raise ValueError(
                "Expected dotted module prefixes for a dependency boundary"
            )


@dataclass(frozen=True)
class ArchitecturePolicy:
    deny: tuple[Boundary, ...] = ()
    cycles: bool = True
    include_conditional: bool = True
    severity: Severity = "warning"

    def __post_init__(self):
        if self.severity not in ("error", "warning", "info"):
            raise ValueError(
                "Expected architecture severity of error, warning, or info"
            )
        if type(self.cycles) is not bool or type(self.include_conditional) is not bool:
            raise ValueError("Expected boolean cycles and include-conditional settings")


def _policy(settings: dict) -> ArchitecturePolicy:
    table = settings.get("architecture", {})
    keys = {"deny", "cycles", "include-conditional", "severity"}
    if not isinstance(table, dict) or table.keys() - keys:
        raise ValueError("Invalid [tool.peaches.architecture] settings")
    rules = table.get("deny", [])
    if not isinstance(rules, list) or any(
        not isinstance(rule, dict) or rule.keys() != {"from", "to"} for rule in rules
    ):
        raise ValueError(
            "Expected an array of architecture deny tables with from and to"
        )
    boundaries = tuple(Boundary(rule["from"], rule["to"]) for rule in rules)
    return ArchitecturePolicy(
        boundaries,
        table.get("cycles", True),
        table.get("include-conditional", True),
        table.get("severity", "warning"),
    )


def _matches(name: str, prefix: str) -> bool:
    return name == prefix or name.startswith(prefix + ".")


def _related(edge: ImportEdge, target: Module) -> RelatedLocation:
    return RelatedLocation(
        edge.source.path, edge.span, f"{edge.source.name} imports {target.name}"
    )


def _cycles(
    pairs: list[tuple[ImportEdge, Module]],
) -> Iterator[list[tuple[ImportEdge, Module]]]:
    adjacency = defaultdict(dict)
    for edge, target in pairs:
        if edge.source != target and not target.is_namespace:
            adjacency[edge.source].setdefault(target, edge)
    visited = set()
    for first in sorted(adjacency):
        if first in visited:
            continue
        visited.add(first)
        active = {first: 0}
        path = []
        stack = [(first, iter(adjacency[first].items()))]
        while stack:
            source, children = stack[-1]
            child = next(children, None)
            if child is None:
                stack.pop()
                del active[source]
                if path:
                    path.pop()
                continue
            target, edge = child
            if target in active:
                yield [*path[active[target] :], (edge, target)]
            elif target not in visited:
                visited.add(target)
                active[target] = len(path) + 1
                path.append((edge, target))
                stack.append((target, iter(adjacency.get(target, {}).items())))


def evaluate_architecture(
    graph: ImportGraph, policy: ArchitecturePolicy
) -> ProjectReport:
    """Report forbidden dependencies and representative static cycle paths."""
    pairs = [
        (edge, candidate)
        for edge in graph.edges
        if edge.resolution == "local"
        and (policy.include_conditional or not edge.conditional)
        for candidate in edge.candidates[:1]
    ]
    findings = defaultdict(list)
    for edge, target in pairs:
        for boundary in policy.deny:
            if _matches(edge.source.name, boundary.source) and _matches(
                target.name, boundary.target
            ):
                findings[edge.source.path].append(
                    Diagnostic(
                        "PCH301",
                        f"Forbidden dependency: {edge.source.name} imports {target.name}",
                        edge.span,
                        policy.severity,
                        "architecture",
                        f"The policy forbids imports from {boundary.source} to {boundary.target}.",
                        (
                            edge.requested,
                            target.path,
                            "conditional" if edge.conditional else "unconditional",
                        ),
                    )
                )
    if policy.cycles:
        for path in _cycles(pairs):
            first, _ = path[0]
            names = (first.source.name, *(target.name for _, target in path))
            findings[first.source.path].append(
                Diagnostic(
                    "PCH302",
                    "Import cycle: " + " -> ".join(names),
                    first.span,
                    policy.severity,
                    "architecture",
                    "These static edges form a cycle. Conditional edges may be inactive at runtime.",
                    names,
                    tuple(_related(edge, target) for edge, target in path[1:]),
                )
            )
    return ProjectReport(
        tuple(
            replace(
                file,
                diagnostics=tuple(
                    sorted(
                        (*file.diagnostics, *findings[file.path]),
                        key=lambda item: (
                            item.span.start,
                            item.code,
                            item.span.end,
                            item.message,
                        ),
                    )
                ),
            )
            for file in graph.report.files
        )
    )


def check_architecture(
    paths: Iterable[str | Path] | str | Path | None = None,
    *,
    policy: ArchitecturePolicy | None = None,
    external_modules: Iterable[str] = (),
    source_roots: Iterable[str | Path] | None = None,
    exclude: Iterable[str] | None = None,
    feature_version: int | None = None,
    config: str | Path | None = None,
) -> ProjectReport:
    """Check source against an explicitly supplied or configured policy."""
    selection = select_sources(
        paths,
        source_roots=source_roots,
        exclude=exclude,
        feature_version=feature_version,
        config=config,
    )
    if policy is None:
        policy = _policy(selection.settings)
    graph = graph_from_session(AnalysisSession(selection), external_modules)
    return evaluate_architecture(graph, policy)
