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
    PYPROJECT_NAME, SourceSelection, configured_strings, force_excluded, read_settings,
    select_sources, source_paths, supported_input, target_minor, validate_target,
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
_FAMILY = re.compile(r"[A-Z]+")
_FILE_TABLES = {"per-file-select", "per-file-ignores", "per-file-target-version"}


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
    source_roots: tuple[Path, ...] = ()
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


def _configured_rules(
    rules: Iterable[Rule] | None, settings: dict,
) -> tuple[tuple[Rule, ...], tuple[Rule, ...]]:
    from .builtins import BUILTIN_RULES, RULE_CATALOG

    builtins = {rule.code: rule for rule in RULE_CATALOG}
    codes = _select_codes(settings.get("select", [rule.code for rule in BUILTIN_RULES]), "lint.select", builtins)
    severity = settings.get("severity", {})
    if not isinstance(severity, dict) or any(
        not _valid_selector(code)
        or not isinstance(value, str)
        or value not in _SEVERITIES
        for code, value in severity.items()
    ):
        raise ValueError(
            "Expected lint.severity to map rule identifiers to error, warning or info"
        )
    available = tuple(
        replace(rule, severity=severity.get(rule.code, severity.get(_family(rule.code), rule.severity)))
        for rule in selected_rules(builtins.values() if rules is None else rules)
    )
    return tuple(rule for rule in available if rules is not None or rule.code in codes), available


def _family(code: str) -> str:
    return code.rstrip("0123456789")


def _valid_selector(code: str) -> bool:
    return bool(_ANALYSIS_CODE.fullmatch(code) or _FAMILY.fullmatch(code))


def _select_codes(value: object, name: str, available: Iterable[str]) -> frozenset[str]:
    codes = configured_strings(value, name)
    if len(codes) != len(set(codes)):
        raise ValueError(f"Duplicate rule identifiers in {name}")
    options = frozenset(available)
    if unknown := sorted(set(codes) - options - {_family(code) for code in options}):
        raise ValueError(f"Unknown built-in rule or family in {name}: {', '.join(unknown)}")
    return frozenset(code for code in options if code in codes or _family(code) in codes)


def _ignored_codes(value: object, name: str) -> frozenset[str]:
    codes = configured_strings(value, name)
    if any(not _valid_selector(code) for code in codes):
        raise ValueError(f"Expected {name} to contain valid rule identifiers")
    return frozenset(codes)


def _lint_settings(selection: SourceSelection) -> tuple[dict, dict[str, Path]]:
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
            settings.keys() - (_FILE_TABLES | {"extend", "profile", "select", "severity", "ignore", "unused-suppressions"})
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
    origins = dict.fromkeys(_FILE_TABLES, selection.config_path.parent.resolve())
    for path, layer in reversed(layers):
        if "profile" in layer or "select" in layer:
            effective.pop("profile", None)
            effective.pop("select", None)
        for key in _FILE_TABLES & layer.keys():
            origins[key] = path.parent.resolve()
        effective.update(layer)
    return effective, origins


@dataclass(frozen=True)
class _FileSettings[T]:
    root: Path
    values: tuple[tuple[str, T], ...]

    def matches(self, path: Path) -> tuple[T, ...]:
        if not self.values or not path.is_relative_to(self.root):
            return ()
        relative = path.relative_to(self.root).as_posix()
        return tuple(value for pattern, value in self.values if fnmatchcase(relative, pattern))


def _file_settings[T](settings: dict, origins: dict[str, Path], key: str, convert: Callable[[object, str], T]) -> _FileSettings[T]:
    table = settings.get(key, {})
    if not isinstance(table, dict) or any(not pattern or "\\" in pattern for pattern in table):
        raise ValueError(f"Expected lint.{key} to map slash-separated globs to values")

    def specificity(pattern: str) -> tuple[bool, int, str]:
        literal = re.sub(r"\[[^\]]*\]|[?*]", "", pattern)
        return pattern == literal, len(literal), pattern

    return _FileSettings(origins[key], tuple(
        (pattern, convert(table[pattern], f"lint.{key}[{pattern!r}]"))
        for pattern in sorted(table, key=specificity, reverse=True)
    ))


@dataclass(frozen=True)
class LintPolicy:
    rules: tuple[Rule, ...]
    available: tuple[Rule, ...]
    ignored: frozenset[str]
    per_file: _FileSettings[frozenset[str]]
    selections: _FileSettings[frozenset[str]]
    targets: _FileSettings[int]
    unused_suppressions: Severity | None
    profile: str | None = None
    source_roots: tuple[Path, ...] = ()

    @classmethod
    def from_selection(
        cls, selection: SourceSelection, rules: Iterable[Rule] | None, profile: str | None = None,
    ) -> "LintPolicy":
        from .builtins import LINT_PROFILES, RULE_CATALOG

        settings, origins = _lint_settings(selection)
        explicit_rules = rules is not None
        configured_profile = settings.get("profile")
        if profile is not None and "profile" in settings and profile != configured_profile:
            raise ValueError("Requested lint profile differs from the configured profile")
        if profile is None:
            profile = configured_profile
        if profile is not None or "profile" in settings:
            if not isinstance(profile, str) or profile not in LINT_PROFILES:
                raise ValueError(f"Unsupported lint profile: {profile!r}")
            if rules is not None or "select" in settings:
                raise ValueError("A versioned lint profile cannot be combined with explicit rule selection")
            rules = LINT_PROFILES[profile]
        ignored = _ignored_codes(settings.get("ignore", []), "lint.ignore")
        configured, available = _configured_rules(rules, settings)
        per_file = _file_settings(settings, origins, "per-file-ignores", _ignored_codes)
        selectable = RULE_CATALOG if explicit_rules else available
        selections = _file_settings(
            settings, origins, "per-file-select",
            lambda value, name: _select_codes(value, name, (rule.code for rule in selectable)),
        )

        def target(value: object, name: str) -> int:
            try:
                minor = target_minor(value)
                validate_target(minor)
            except ValueError as error:
                raise ValueError(f"{name}: {error}") from error
            return minor

        targets = _file_settings(settings, origins, "per-file-target-version", target)
        audit = settings.get("unused-suppressions")
        if audit is not None and (not isinstance(audit, str) or audit not in _SEVERITIES):
            raise ValueError("Expected lint.unused-suppressions to be error, warning or info")
        if profile is not None:
            referenced = ignored.union(*(codes for _, codes in per_file.values), settings.get("severity", {}))
            allowed = {rule.code for rule in configured} | {_family(rule.code) for rule in configured}
            if unsupported := sorted(referenced - allowed):
                raise ValueError(f"Rule outside {profile}: {', '.join(unsupported)}")
        return cls(
            tuple(rule for rule in configured if rule.code not in ignored and _family(rule.code) not in ignored),
            available, ignored, per_file,
            _FileSettings(selections.root, ()) if explicit_rules else selections,
            targets, audit,
            profile, selection.roots,
        )

    def rules_for(self, path: str) -> tuple[Rule, ...]:
        file = Path(path)
        project_file = file.name == PYPROJECT_NAME
        resolved = file.resolve()
        choices = self.selections.matches(resolved)
        rules = tuple(rule for rule in self.available if rule.code in choices[0]) if choices else self.rules
        ignored = self.ignored.union(*self.per_file.matches(resolved))
        return tuple(
            rule for rule in rules if rule.project_file == project_file
            and rule.code not in ignored and _family(rule.code) not in ignored
        )

    @property
    def includes_projects(self) -> bool:
        selected = {rule.code for rule in self.rules}.union(*(codes for _, codes in self.selections.values))
        return any(rule.project_file and rule.code in selected for rule in self.available)

    def target_for(self, path: Path, default: int | None, explicit: int | None = None) -> int | None:
        if explicit is not None:
            return explicit
        matches = self.targets.matches(path.resolve())
        return matches[0] if matches else default


@dataclass(frozen=True)
class InlineIgnore:
    start: Position
    codes: frozenset[str]
    file_wide: bool = False
    blanket: bool = False


@dataclass(frozen=True)
class IgnoreDirectives:
    comments: tuple[InlineIgnore, ...]
    lines: dict[int, frozenset[str]]
    file_codes: frozenset[str]


def inline_ignores(file: SourceContext) -> IgnoreDirectives:
    from .builtins import BUILTIN_RULES, RULE_CATALOG

    if "# peaches:" not in file.source and "noqa" not in file.source.lower():
        return IgnoreDirectives((), {}, frozenset())
    ruff_codes = frozenset(rule.code for rule in RULE_CATALOG if rule not in BUILTIN_RULES and not rule.project_file)
    comments = []
    lines = {}
    file_codes = set()
    for token in file.tokens:
        if token.kind != "COMMENT":
            continue
        line = token.span.start.line
        file_wide = False
        blanket = False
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
            blanket = match[1] is None
            codes = ruff_codes if blanket else ruff_codes.intersection(re.findall(r"[A-Z]+[0-9]+", match[1].upper()))
        if codes:
            comments.append(InlineIgnore(token.span.start, codes, file_wide, blanket))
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


def _unused_suppressions(
    ignored: IgnoreDirectives, rules: tuple[Rule, ...], findings: tuple[Diagnostic, ...], severity: Severity,
) -> Iterable[Diagnostic]:
    enabled = {rule.code for rule in rules}
    directives = sorted(ignored.comments, key=lambda comment: comment.file_wide)
    used: dict[Position, set[str]] = {}
    for finding in findings:
        for comment in directives:
            if finding.code in comment.codes and (
                comment.file_wide or comment.start.line == finding.span.start.line
                or finding.code == "F406" and comment.start.line == finding.span.end.line
            ):
                used.setdefault(comment.start, set()).add(finding.code)
                break
    for comment in directives:
        candidate = comment.codes & enabled
        if not candidate or comment.blanket and used.get(comment.start):
            continue
        if unused := candidate - used.get(comment.start, set()):
            message = "Unused blanket suppression" if comment.blanket else "Unused suppression for " + ", ".join(sorted(unused))
            yield Diagnostic("PCH002", message, Span(comment.start, comment.start), severity, "style")


def _evaluate(file: SourceContext, rule: Rule, source_roots: tuple[Path, ...] = ()) -> Iterable[Diagnostic]:
    try:
        context = RuleContext(file, rule.requires, source_roots)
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
    stdin_source: bytes | None = None,
    stdin_filename: str | Path | None = None,
) -> ProjectReport:
    """Evaluate selected lint rules on Python and eligible project files."""
    if stdin_source is None and stdin_filename is not None:
        raise ValueError("A stdin filename requires input from stdin")
    if stdin_source is not None and paths is not None:
        raise ValueError("Lint stdin cannot be combined with source paths")
    selection = select_sources(
        paths,
        source_roots=source_roots,
        exclude=exclude,
        feature_version=feature_version,
        config=config,
        isolated=isolated,
        nearest=True,
    )
    policy = LintPolicy.from_selection(selection, rules, profile)
    def target(path: Path) -> int | None:
        return policy.target_for(path, selection.feature_version, feature_version)

    if stdin_source is None:
        inputs = source_paths(selection, include_pyproject=policy.includes_projects)
        files = tuple(_lint_path(path, target(path), policy) for path in sorted(inputs))
    else:
        path = Path("stdin.py" if stdin_filename is None else stdin_filename)
        if not supported_input(path, policy.includes_projects):
            raise ValueError(f"Unsupported lint stdin filename: {path}")
        files = () if force_excluded(path, selection) else (_lint_source(path, stdin_source, target(path), policy),)
    if policy.profile and not files:
        raise ValueError(f"{policy.profile} selected no Python files")
    return ProjectReport(files)


def _lint_path(path: Path, feature_version: int | None, policy: LintPolicy) -> FileReport:
    if path.name == PYPROJECT_NAME and not policy.rules_for(path.as_posix()):
        return FileReport(path.as_posix(), (), ())
    return _lint_source(path, path.read_bytes(), feature_version, policy)


def _lint_source(path: Path, raw: bytes, feature_version: int | None, policy: LintPolicy) -> FileReport:
    if path.name != PYPROJECT_NAME:
        return lint_file(analyse_source(path, raw, feature_version), policy)
    name = path.as_posix()
    rules = policy.rules_for(name)
    if not rules:
        return FileReport(name, (), ())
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
    rules = policy.rules_for(file.path)
    findings = tuple(evaluate_file(file, rules, source_roots=policy.source_roots))
    visible = tuple(visible_findings(findings, ignored))
    if policy.unused_suppressions and not file.diagnostics:
        visible += tuple(_unused_suppressions(ignored, rules, findings, policy.unused_suppressions))
    suppressed = (
        tuple(finding for finding in findings if _is_ignored(finding, ignored))
        if policy.profile or policy.unused_suppressions else ()
    )
    return file_report(file, visible, suppressed=suppressed)


def rule_inventory(
    *, profile: str | None = None, config: str | Path | None = None, path: str | None = None,
    requested: Iterable[str] = (),
) -> dict:
    """Report the availability and effective activation of known and requested rules."""
    from .advice import BUILTIN_ADVISORIES
    from .builtins import LINT_PROFILES, QUALIFIED_CORE_RULES, RULE_CATALOG, WISPSY_CORE_V2
    from .python_versions import PYTHON_ADVISORY_CODES

    selection = select_sources(None, config=config, nearest=True)
    policy = LintPolicy.from_selection(selection, None, profile)
    effective = policy.rules_for(path) if path is not None else policy.rules
    enabled = {rule.code: rule.severity for rule in effective}
    if policy.unused_suppressions:
        enabled["PCH002"] = policy.unused_suppressions
    implemented = {"PCH002", *(rule.code for rule in RULE_CATALOG)}
    qualified = {rule.code for rule in QUALIFIED_CORE_RULES}
    if policy.profile == WISPSY_CORE_V2:
        qualified.update(rule.code for rule in LINT_PROFILES[WISPSY_CORE_V2])
    ruff_mappings = {code: code for code in qualified}
    ruff_mappings.update(PCH001="W291 (nonblank lines)")
    if policy.profile == WISPSY_CORE_V2:
        ruff_mappings["RUF200"] = "RUF200 (project syntax and metadata)"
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
                "ruff_mapping": ruff_mappings.get(code),
                "aliases": [],
            }
            for code in sorted(implemented | advisory | set(requested))
        ],
    }


def evaluate_file(
    file: SourceContext, rules: tuple[Rule, ...], *, source_roots: tuple[Path, ...] = (),
) -> Iterable[Diagnostic]:
    for rule in rules:
        if not rule.project_file and (
            not file.diagnostics or file._rejected_tree is not None and "parsed_tree" in rule.requires
        ):
            yield from _evaluate(file, rule, source_roots)
