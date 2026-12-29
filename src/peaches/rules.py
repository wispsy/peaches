"""Explicit registration and evaluation of trusted Python rules."""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from fnmatch import fnmatchcase
from importlib import import_module
from pathlib import Path

from parse_py3 import ParseResult, Position, Span

from .analysis import (
    _ANALYSIS_CODE,
    _ANALYSIS_ID,
    Analysis,
    analyse_source,
    SourceContext,
    _analysis_requirements,
    _AnalysisContext,
)
from .checker import FileReport, ProjectReport, file_report
from .diagnostics import Category, Diagnostic, RelatedLocation, Severity, SourceEdit
from .discovery import (
    PYPROJECT_NAME, SourceSelection, configured_strings, read_settings, select_sources, source_paths,
)

_SEVERITIES = frozenset(("error", "warning", "info"))
_CATEGORIES = frozenset(
    ("syntax", "compatibility", "correctness", "style", "architecture")
)
_INLINE_IGNORE = re.compile(
    rf"# peaches:[ \t]*ignore\[[ \t]*({_ANALYSIS_ID}(?:[ \t]*,[ \t]*{_ANALYSIS_ID})*)[ \t]*\][ \t]*"
)
_NOQA = re.compile(
    r"#[ \t]*noqa\b(?:[ \t]*:[ \t]*([A-Z]+[0-9]+(?:[ ,\t]+[A-Z]+[0-9]+)*))?", re.IGNORECASE
)
_FILE_NOQA = re.compile(
    r"#[ \t]*(?:ruff|flake8):[ \t]*noqa\b"
    r"(?:[ \t]*:[ \t]*([A-Z]+[0-9]+(?:[ ,\t]+[A-Z]+[0-9]+)*))?"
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
class RuleContext(_AnalysisContext):
    _consumer = "Rule"
    _error_type = RuleError


@dataclass(frozen=True)
class Rule:
    code: str
    evaluate: Callable[[RuleContext], Iterable[Finding]]
    severity: Severity = "error"
    category: Category = "correctness"
    requires: frozenset[Analysis] = frozenset()
    project_file: bool = False

    def __post_init__(self):
        if not _ANALYSIS_CODE.fullmatch(self.code):
            raise ValueError(f"Invalid rule identifier: {self.code!r}")
        if not callable(self.evaluate):
            raise TypeError(f"Expected a callable for rule {self.code}")
        if self.severity not in _SEVERITIES or self.category not in _CATEGORIES:
            raise ValueError(f"Invalid severity or category for rule {self.code}")
        requires = _analysis_requirements(self.requires, f"rule {self.code}")
        if self.project_file and requires:
            raise ValueError("Project file rules cannot request Python analyses")
        if "parsed_tree" in requires and not requires <= {"parsed_tree", "tokens"}:
            raise ValueError("The parsed_tree analysis can only be combined with tokens")
        object.__setattr__(self, "requires", requires)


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
    from .builtins import BUILTIN_RULES, RULE_CATALOG

    builtins = {rule.code: rule for rule in RULE_CATALOG}
    codes = configured_strings(
        settings.get("select", [rule.code for rule in BUILTIN_RULES]), "lint.select"
    )
    if unknown := sorted(set(codes) - builtins.keys()):
        raise ValueError(f"Unknown built-in rule in lint.select: {', '.join(unknown)}")
    if len(codes) != len(set(codes)):
        raise ValueError("Duplicate rule identifiers in lint.select")
    severity = settings.get("severity", {})
    if not isinstance(severity, dict) or any(
        not _ANALYSIS_CODE.fullmatch(code)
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
    if any(not _ANALYSIS_CODE.fullmatch(code) for code in codes):
        raise ValueError(f"Expected {name} to contain valid rule identifiers")
    return frozenset(codes)


def _lint_settings(selection: SourceSelection) -> tuple[dict, Path]:
    """Resolve explicit lint-only inheritance from oldest parent to child."""
    path, document = selection.config_path, selection.settings
    layers = []
    seen = set()
    while True:
        identity = path.resolve()
        if identity in seen:
            raise ValueError(f"Lint configuration inheritance cycle at {path}")
        seen.add(identity)
        settings = document.get("lint", {})
        if not isinstance(settings, dict):
            raise ValueError("Expected a [tool.peaches.lint] table")
        if unknown := sorted(
            settings.keys() - {"extend", "profile", "select", "severity", "ignore", "per-file-ignores"}
        ):
            raise ValueError(f"Unknown lint setting: {', '.join(unknown)}")
        if "profile" in settings and "select" in settings:
            raise ValueError("A versioned lint profile cannot be combined with explicit rule selection")
        layer = settings.copy()
        layers.append((path, layer))
        if "extend" not in layer:
            break
        parent = layer.pop("extend")
        if not isinstance(parent, str) or not parent.strip():
            raise ValueError(f"Expected lint.extend to be a nonempty TOML path in {path}")
        parent_path = path.parent / parent
        try:
            path, document, _ = read_settings(parent_path)
        except ValueError as error:
            raise ValueError(f"{parent_path}: {error}") from error

    effective = {}
    per_file_dir = selection.config_path.parent.resolve()
    for path, layer in reversed(layers):
        if "profile" in layer or "select" in layer:
            effective.pop("profile", None)
            effective.pop("select", None)
        if "per-file-ignores" in layer:
            per_file_dir = path.parent.resolve()
        effective.update(layer)
    return effective, per_file_dir


@dataclass(frozen=True)
class LintPolicy:
    rules: tuple[Rule, ...]
    config_dir: Path
    per_file: tuple[tuple[str, frozenset[str]], ...]
    profile: str | None = None

    @classmethod
    def from_selection(
        cls, selection: SourceSelection, rules: Iterable[Rule] | None, profile: str | None = None,
    ) -> "LintPolicy":
        from .builtins import QUALIFIED_CORE_RULES, WISPSY_CORE_V1

        settings, per_file_dir = _lint_settings(selection)
        configured_profile = settings.get("profile")
        if profile is not None and "profile" in settings and profile != configured_profile:
            raise ValueError("Requested lint profile differs from the configured profile")
        if profile is None:
            profile = configured_profile
        if profile is not None or "profile" in settings:
            if profile != WISPSY_CORE_V1:
                raise ValueError(f"Unsupported lint profile: {profile!r}")
            if rules is not None or "select" in settings:
                raise ValueError("A versioned lint profile cannot be combined with explicit rule selection")
            rules = QUALIFIED_CORE_RULES
        ignored = _ignored_codes(settings.get("ignore", []), "lint.ignore")
        file_ignores = settings.get("per-file-ignores", {})
        if not isinstance(file_ignores, dict) or "" in file_ignores:
            raise ValueError("Expected lint.per-file-ignores to map globs to rule IDs")
        configured = _configured_rules(rules, settings)
        per_file = tuple(
            (pattern, _ignored_codes(value, f"lint.per-file-ignores[{pattern!r}]"))
            for pattern, value in file_ignores.items()
        )
        if profile is not None:
            referenced = ignored.union(*(codes for _, codes in per_file), settings.get("severity", {}))
            if unsupported := sorted(referenced - {rule.code for rule in configured}):
                raise ValueError(f"Rule outside {profile}: {', '.join(unsupported)}")
        return cls(
            tuple(rule for rule in configured if rule.code not in ignored),
            per_file_dir,
            per_file,
            profile,
        )

    def rules_for(self, path: str) -> tuple[Rule, ...]:
        file = Path(path)
        project_file = file.name == PYPROJECT_NAME
        rules = tuple(rule for rule in self.rules if rule.project_file == project_file)
        if not self.per_file:
            return rules
        resolved = file.resolve()
        if not resolved.is_relative_to(self.config_dir):
            return rules
        relative = resolved.relative_to(self.config_dir).as_posix()
        ignored = frozenset().union(
            *(
                codes
                for pattern, codes in self.per_file
                if fnmatchcase(relative, pattern)
            )
        )
        return tuple(rule for rule in rules if rule.code not in ignored)


@dataclass(frozen=True)
class InlineIgnore:
    start: Position
    codes: frozenset[str]
    file_wide: bool = False


@dataclass(frozen=True)
class IgnoreDirectives:
    comments: tuple[InlineIgnore, ...]
    lines: dict[int, frozenset[str]]
    file_codes: frozenset[str]


def inline_ignores(file: SourceContext) -> IgnoreDirectives:
    from .ruff_profile import RUFF_CORE_RULES, RUFF_STATEMENT_RULES, RUFF_WILDCARD_RULE

    if "# peaches:" not in file.source and "noqa" not in file.source.lower():
        return IgnoreDirectives((), {}, frozenset())
    ruff_codes = frozenset(
        rule.code for rule in (*RUFF_CORE_RULES, *RUFF_STATEMENT_RULES, RUFF_WILDCARD_RULE)
    )
    comments = []
    lines = {}
    file_codes = set()
    for token in file.tokens:
        if token.kind != "COMMENT":
            continue
        line = token.span.start.line
        file_wide = False
        if match := _INLINE_IGNORE.fullmatch(token.text):
            codes = frozenset(code.strip() for code in match[1].split(","))
        else:
            if file.lines[line - 1].lstrip().startswith("#"):
                match = _FILE_NOQA.search(token.text)
                file_wide = match is not None
            if match is None:
                match = _NOQA.match(token.text)
            if match is None:
                continue
            if match[1] is None and token.text[match.end() :].lstrip().startswith(":"):
                continue
            codes = (
                ruff_codes
                if match[1] is None
                else ruff_codes & set(re.findall(r"[A-Z]+[0-9]+", match[1].upper()))
            )
        if codes:
            comments.append(InlineIgnore(token.span.start, codes, file_wide))
            if file_wide:
                file_codes.update(codes)
            else:
                lines[line] = codes
    return IgnoreDirectives(tuple(comments), lines, frozenset(file_codes))


def visible_findings(
    findings: Iterable[Diagnostic], ignored: IgnoreDirectives
) -> Iterable[Diagnostic]:
    for finding in findings:
        if not _is_ignored(finding, ignored):
            yield finding


def _is_ignored(finding: Diagnostic, ignored: IgnoreDirectives) -> bool:
    if finding.code in ignored.file_codes or finding.code in ignored.lines.get(finding.span.start.line, ()):
        return True
    # A continued wildcard import carries its noqa on the final physical line.
    return finding.code == "F406" and finding.code in ignored.lines.get(finding.span.end.line, ())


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
    profile: str | None = None,
    isolated: bool = False,
) -> ProjectReport:
    """Evaluate selected lint rules on Python and eligible project files."""
    selection = select_sources(
        paths,
        source_roots=source_roots,
        exclude=exclude,
        feature_version=feature_version,
        config=config,
        isolated=isolated,
    )
    policy = LintPolicy.from_selection(selection, rules, profile)
    paths = source_paths(selection, include_pyproject=any(rule.project_file for rule in policy.rules))
    files = tuple(_lint_path(path, selection.feature_version, policy) for path in sorted(paths))
    if policy.profile and not files:
        raise ValueError(f"{policy.profile} selected no Python files")
    return ProjectReport(files)


def _lint_path(path: Path, feature_version: int | None, policy: LintPolicy) -> FileReport:
    if path.name != PYPROJECT_NAME:
        return lint_file(analyse_source(path, path.read_bytes(), feature_version), policy)
    name = path.as_posix()
    rules = policy.rules_for(name)
    if not rules:
        return FileReport(name, (), ())
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        from .project_toml import toml_position

        prefix = raw[:error.start].decode("utf-8")
        line = prefix.rsplit("\n", 1)[-1]
        point = toml_position(prefix, prefix.count("\n") + 1, len(line) + 1)
        span = Span(point, point)
        return FileReport(
            name,
            tuple(
                Diagnostic(rule.code, "Expected UTF-8 in pyproject.toml", span, rule.severity, rule.category)
                for rule in rules
            ),
            (),
        )
    file = SourceContext(name, ParseResult(name, text, None))
    findings = tuple(finding for rule in rules for finding in _evaluate(file, rule))
    if not findings or "# peaches:" not in text:
        return file_report(file, findings)

    from .toml_keys import toml_comments

    ignored = {
        line: frozenset(code.strip() for code in match[1].split(","))
        for line, comment in toml_comments(text)
        if (match := _INLINE_IGNORE.fullmatch(comment))
    }
    visible = []
    suppressed = []
    for finding in findings:
        span = finding.span
        # Encoding and syntax failures have no suppressible source key.
        if span.start != span.end and finding.code in ignored.get(span.start.line, ()):
            suppressed.append(finding)
        else:
            visible.append(finding)
    return file_report(file, visible, suppressed=tuple(suppressed))


def lint_file(file: SourceContext, policy: LintPolicy) -> FileReport:
    ignored = inline_ignores(file)
    findings = tuple(evaluate_file(file, policy.rules_for(file.path)))
    visible = tuple(visible_findings(findings, ignored))
    suppressed = (
        tuple(finding for finding in findings if _is_ignored(finding, ignored))
        if policy.profile else ()
    )
    return file_report(file, visible, suppressed=suppressed)


def rule_inventory(
    *, profile: str | None = None, config: str | Path | None = None, path: str | None = None,
    requested: Iterable[str] = (),
) -> dict:
    """Report the availability and effective activation of known and requested rules."""
    from .advice import BUILTIN_ADVISORIES
    from .builtins import QUALIFIED_CORE_RULES, RULE_CATALOG
    from .python_versions import PYTHON_ADVISORY_CODES

    policy = LintPolicy.from_selection(select_sources(None, config=config), None, profile)
    effective = policy.rules_for(path) if path is not None else policy.rules
    enabled = {rule.code: rule.severity for rule in effective}
    implemented = {rule.code for rule in RULE_CATALOG}
    qualified = {rule.code for rule in QUALIFIED_CORE_RULES}
    advisory = {item.code for item in BUILTIN_ADVISORIES} | PYTHON_ADVISORY_CODES
    return {
        "schema": 1,
        "profile": policy.profile,
        "syntax": "required",
        "rules": [
            {
                "code": code,
                "status": (
                    "qualified" if code in qualified else "experimental" if code in implemented
                    else "advisory" if code in advisory else "unsupported"
                ),
                "enabled": code in enabled,
                "severity": enabled.get(code),
                "ruff_mapping": code if code in qualified and code.startswith("F")
                else "W291 (nonblank lines)" if code == "PCH001" else None,
                "aliases": [],
            }
            for code in sorted(implemented | advisory | set(requested))
        ],
    }


def evaluate_file(file: SourceContext, rules: tuple[Rule, ...]) -> Iterable[Diagnostic]:
    for rule in rules:
        if not rule.project_file and (
            not file.diagnostics or file._rejected_tree is not None and "parsed_tree" in rule.requires
        ):
            yield from _evaluate(file, rule)
