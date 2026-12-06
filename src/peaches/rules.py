"""Explicit registration and evaluation of trusted Python rules."""

import ast
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from fnmatch import fnmatchcase
from importlib import import_module
from pathlib import Path
from typing import Literal

from parse_py3 import ImportSite, Position, Span, Token

from .analysis import AnalysisSession, LexicalScope, SourceContext
from .bindings import BindingIndex
from .checker import ProjectReport, file_report
from .diagnostics import Category, Diagnostic, RelatedLocation, Severity, SourceEdit
from .discovery import SourceSelection, configured_strings, select_sources

Analysis = Literal["tree", "tokens", "imports", "scope", "bindings"]
_ANALYSES = frozenset(("tree", "tokens", "imports", "scope", "bindings"))
_SEVERITIES = frozenset(("error", "warning", "info"))
_CATEGORIES = frozenset(
    ("syntax", "compatibility", "correctness", "style", "architecture")
)
_RULE_ID = r"[A-Z][A-Z0-9_-]*[0-9][A-Z0-9_-]*"
_RULE_CODE = re.compile(_RULE_ID)
_INLINE_IGNORE = re.compile(
    rf"# peaches:[ \t]*ignore\[[ \t]*({_RULE_ID}(?:[ \t]*,[ \t]*{_RULE_ID})*)[ \t]*\][ \t]*"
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

    @property
    def bindings(self) -> BindingIndex:
        self._require("bindings")
        bindings = self._source.bindings
        assert bindings is not None
        return bindings


@dataclass(frozen=True)
class Rule:
    code: str
    evaluate: Callable[[RuleContext], Iterable[Finding]]
    severity: Severity = "error"
    category: Category = "correctness"
    requires: frozenset[Analysis] = frozenset()

    def __post_init__(self):
        if not _RULE_CODE.fullmatch(self.code):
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


def _configured_rules(rules: Iterable[Rule] | None, settings: dict) -> tuple[Rule, ...]:
    from .builtins import BUILTIN_RULES

    builtins = {rule.code: rule for rule in BUILTIN_RULES}
    codes = configured_strings(settings.get("select", list(builtins)), "lint.select")
    if unknown := sorted(set(codes) - builtins.keys()):
        raise ValueError(f"Unknown built-in rule in lint.select: {', '.join(unknown)}")
    if len(codes) != len(set(codes)):
        raise ValueError("Duplicate rule identifiers in lint.select")
    severity = settings.get("severity", {})
    if not isinstance(severity, dict) or any(
        not _RULE_CODE.fullmatch(code)
        or not isinstance(value, str)
        or value not in _SEVERITIES
        for code, value in severity.items()
    ):
        raise ValueError(
            "Expected lint.severity to map rule identifiers to error, warning or info"
        )
    if rules is None:
        rules = (builtins[code] for code in codes)
    return tuple(
        replace(rule, severity=severity[rule.code]) if rule.code in severity else rule
        for rule in selected_rules(rules)
    )


def _ignored_codes(value: object, name: str) -> frozenset[str]:
    codes = configured_strings(value, name)
    if any(not _RULE_CODE.fullmatch(code) for code in codes):
        raise ValueError(f"Expected {name} to contain valid rule identifiers")
    return frozenset(codes)


@dataclass(frozen=True)
class LintPolicy:
    rules: tuple[Rule, ...]
    config_dir: Path
    per_file: tuple[tuple[str, frozenset[str]], ...]

    @classmethod
    def from_selection(
        cls, selection: SourceSelection, rules: Iterable[Rule] | None
    ) -> "LintPolicy":
        settings = selection.settings.get("lint", {})
        if not isinstance(settings, dict):
            raise ValueError("Expected a [tool.peaches.lint] table")
        if unknown := sorted(
            settings.keys() - {"select", "severity", "ignore", "per-file-ignores"}
        ):
            raise ValueError(f"Unknown lint setting: {', '.join(unknown)}")
        ignored = _ignored_codes(settings.get("ignore", []), "lint.ignore")
        file_ignores = settings.get("per-file-ignores", {})
        if not isinstance(file_ignores, dict) or "" in file_ignores:
            raise ValueError("Expected lint.per-file-ignores to map globs to rule IDs")
        return cls(
            tuple(
                rule
                for rule in _configured_rules(rules, settings)
                if rule.code not in ignored
            ),
            selection.config_path.parent.resolve(),
            tuple(
                (pattern, _ignored_codes(value, f"lint.per-file-ignores[{pattern!r}]"))
                for pattern, value in file_ignores.items()
            ),
        )

    def rules_for(self, path: str) -> tuple[Rule, ...]:
        if not self.per_file:
            return self.rules
        resolved = Path(path).resolve()
        if not resolved.is_relative_to(self.config_dir):
            return self.rules
        relative = resolved.relative_to(self.config_dir).as_posix()
        ignored = frozenset().union(
            *(
                codes
                for pattern, codes in self.per_file
                if fnmatchcase(relative, pattern)
            )
        )
        return tuple(rule for rule in self.rules if rule.code not in ignored)


@dataclass(frozen=True)
class InlineIgnore:
    start: Position
    codes: frozenset[str]


def inline_ignores(file: SourceContext) -> dict[int, InlineIgnore]:
    if "# peaches:" not in file.source:
        return {}
    directives = {}
    for token in file.tokens:
        if token.kind == "COMMENT" and (match := _INLINE_IGNORE.fullmatch(token.text)):
            directives[token.span.start.line] = InlineIgnore(
                token.span.start,
                frozenset(code.strip() for code in match[1].split(",")),
            )
    return directives


def visible_findings(
    findings: Iterable[Diagnostic], ignored: dict[int, InlineIgnore]
) -> Iterable[Diagnostic]:
    for finding in findings:
        directive = ignored.get(finding.span.start.line)
        if directive is None or finding.code not in directive.codes:
            yield finding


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
    rules: Iterable[Rule] | None = None,
    feature_version: int | None = None,
    source_roots: Iterable[str | Path] | None = None,
    exclude: Iterable[str] | None = None,
    config: str | Path | None = None,
) -> ProjectReport:
    """Evaluate selected rules against statically read Python files."""
    selection = select_sources(
        paths,
        source_roots=source_roots,
        exclude=exclude,
        feature_version=feature_version,
        config=config,
    )
    policy = LintPolicy.from_selection(selection, rules)
    return ProjectReport(
        tuple(
            file_report(
                file,
                visible_findings(
                    evaluate_file(file, policy.rules_for(file.path)),
                    inline_ignores(file),
                ),
            )
            for file in AnalysisSession(selection).files()
        )
    )


def evaluate_file(file: SourceContext, rules: tuple[Rule, ...]) -> Iterable[Diagnostic]:
    if not file.diagnostics:
        for rule in rules:
            yield from _evaluate(file, rule)
