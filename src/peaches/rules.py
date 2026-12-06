"""Explicit registration and evaluation of trusted Python rules."""

import ast
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import Literal

from parse_py3 import ImportSite, Span, Token

from .analysis import LexicalScope, SourceContext, analyse_files
from .checker import ProjectReport, file_report
from .diagnostics import Category, Diagnostic, RelatedLocation, Severity, SourceEdit
from .discovery import select_sources

Analysis = Literal["tree", "tokens", "imports", "scope"]
_ANALYSES = frozenset(("tree", "tokens", "imports", "scope"))
_SEVERITIES = frozenset(("error", "warning", "info"))
_CATEGORIES = frozenset(
    ("syntax", "compatibility", "correctness", "style", "architecture")
)


class RuleError(RuntimeError):
    """A rule could not be loaded or evaluated."""


@dataclass(frozen=True)
class Finding:
    span: Span
    message: str
    explanation: str | None = None
    evidence: tuple[str, ...] = ()
    related: tuple[RelatedLocation, ...] = ()
    edits: tuple[SourceEdit, ...] = ()


@dataclass(frozen=True)
class RuleContext:
    _source: SourceContext
    _requires: frozenset[Analysis]

    @property
    def source(self) -> str:
        return self._source.source

    @property
    def path(self) -> str:
        return self._source.path

    @property
    def lines(self) -> tuple[str, ...]:
        return self._source.lines

    def span(self, node: ast.stmt | ast.expr) -> Span:
        return self._source.span(node)

    def position(self, line: int, byte_column: int):
        return self._source.position(line, byte_column)

    def _require(self, name: Analysis) -> None:
        if name not in self._requires:
            raise RuleError(f"Rule must declare the {name!r} analysis")

    @property
    def tree(self) -> ast.Module:
        self._require("tree")
        return self._source.tree

    @property
    def tokens(self) -> tuple[Token, ...]:
        self._require("tokens")
        return self._source.tokens

    @property
    def imports(self) -> tuple[ImportSite, ...]:
        self._require("imports")
        return self._source.imports

    @property
    def scope(self) -> LexicalScope:
        self._require("scope")
        return self._source.scope


@dataclass(frozen=True)
class Rule:
    code: str
    evaluate: Callable[[RuleContext], Iterable[Finding]]
    severity: Severity = "error"
    category: Category = "correctness"
    requires: frozenset[Analysis] = frozenset()

    def __post_init__(self):
        if not re.fullmatch(r"[A-Z][A-Z0-9_-]*[0-9][A-Z0-9_-]*", self.code):
            raise ValueError(f"Invalid rule identifier: {self.code!r}")
        if not callable(self.evaluate):
            raise TypeError(f"Expected a callable for rule {self.code}")
        if self.severity not in _SEVERITIES or self.category not in _CATEGORIES:
            raise ValueError(f"Invalid severity or category for rule {self.code}")
        needed = frozenset(self.requires)
        if needed - _ANALYSES:
            raise ValueError(
                f"Unknown analyses for rule {self.code}: {sorted(needed - _ANALYSES)}"
            )
        object.__setattr__(self, "requires", needed)


def load_rule(reference: str) -> Rule:
    """Load a trusted rule by its module and exported name."""
    module, separator, name = reference.partition(":")
    if not separator or not module or not name:
        raise RuleError(
            f"Expected a rule reference such as my_package.rules:rule, got {reference!r}"
        )
    try:
        rule = getattr(import_module(module), name)
    except Exception as error:
        raise RuleError(f"Could not load rule {reference}: {error}") from error
    if not isinstance(rule, Rule):
        raise RuleError(f"{reference} does not export a Peaches Rule")
    return rule


def selected_rules(rules: Iterable[Rule]) -> tuple[Rule, ...]:
    ordered = tuple(sorted(rules, key=lambda rule: rule.code))
    if len({rule.code for rule in ordered}) != len(ordered):
        raise ValueError("Duplicate rule identifiers")
    return ordered


def _evaluate(file: SourceContext, rule: Rule) -> Iterable[Diagnostic]:
    try:
        context = RuleContext(file, rule.requires)
        for finding in rule.evaluate(context):
            span = finding.span
            if span.start > span.end or any(
                file.position(point.line, point.byte_column) != point
                for point in (span.start, span.end)
            ):
                raise ValueError("Finding span lies outside the source")
            yield Diagnostic(
                rule.code,
                finding.message,
                span,
                rule.severity,
                rule.category,
                finding.explanation,
                tuple(finding.evidence),
                tuple(finding.related),
                tuple(finding.edits),
            )
    except Exception as error:
        raise RuleError(f"{rule.code} failed on {file.path}: {error}") from error


def lint(
    paths: Iterable[str | Path] | str | Path | None = None,
    *,
    rules: Iterable[Rule],
    feature_version: int | None = None,
    source_roots: Iterable[str | Path] | None = None,
    exclude: Iterable[str] | None = None,
    config: str | Path | None = None,
) -> ProjectReport:
    """Evaluate explicitly selected rules against statically read Python files."""
    ordered = selected_rules(rules)
    selection = select_sources(
        paths,
        source_roots=source_roots,
        exclude=exclude,
        feature_version=feature_version,
        config=config,
    )
    return ProjectReport(
        tuple(
            file_report(file, evaluate_file(file, ordered))
            for file in analyse_files(selection)
        )
    )


def evaluate_file(file: SourceContext, rules: tuple[Rule, ...]) -> Iterable[Diagnostic]:
    if not file.diagnostics:
        for rule in rules:
            yield from _evaluate(file, rule)
