"""Curated built-in Peaches rules."""

from collections.abc import Iterator

from parse_py3 import Span

from .analysis import LexicalScope
from .async_rules import ASYNC_RULES
from .bugbear_rules import BUGBEAR_RULES
from .diagnostics import SourceEdit
from .import_sorting import I001
from .modernization_rules import PYI001, UP017, UP019
from .project_toml import RUF200
from .ruff_profile import RUFF_CORE_RULES, RUFF_STATEMENT_RULES, RUFF_WILDCARD_RULE
from .rules import Finding, Rule, RuleContext
from .security_rules import SECURITY_RULES
from .simplification_rules import SIMPLIFICATION_RULES


def _trailing_whitespace(context: RuleContext) -> Iterator[Finding]:
    strings = iter(
        token.span
        for token in context.tokens
        if token.kind in {"STRING", "FSTRING_MIDDLE", "TSTRING_MIDDLE"}
    )
    string = next(strings, None)
    for line_number, line in enumerate(context.lines, 1):
        content = line.rstrip("\r\n")
        trimmed = content.rstrip(" \t")
        if not trimmed or content == trimmed:
            continue
        start = context.position(line_number, len(trimmed.encode("utf-8")))
        end = context.position(line_number, len(content.encode("utf-8")))
        while string is not None and string.end <= start:
            string = next(strings, None)
        if string is not None and string.start < end:
            continue
        span = Span(start, end)
        yield Finding(
            span,
            "Trailing whitespace",
            edits=(SourceEdit(span, "", content[len(trimmed) :], "safe"),),
        )


def _global_in_function(context: RuleContext) -> Iterator[Finding]:
    def visit(scope: LexicalScope) -> Iterator[Finding]:
        if scope.kind == "function":
            for declaration in scope.declarations:
                if declaration.kind == "global":
                    yield Finding(
                        declaration.span,
                        "Global declaration in a function",
                        explanation="Pass state explicitly to keep function dependencies visible.",
                        evidence=declaration.names,
                    )
        for child in scope.children:
            yield from visit(child)

    yield from visit(context.scope)


TRAILING_WHITESPACE = Rule(
    "PCH001",
    _trailing_whitespace,
    category="style",
    requires={"tokens"},
)
GLOBAL_IN_FUNCTION = Rule("PCH101", _global_in_function, requires={"scope"})
BUILTIN_RULES = (TRAILING_WHITESPACE, GLOBAL_IN_FUNCTION)
RULE_CATALOG = (
    *BUILTIN_RULES, *RUFF_CORE_RULES, *RUFF_STATEMENT_RULES, RUFF_WILDCARD_RULE,
    RUF200, I001, PYI001, UP017, UP019, *ASYNC_RULES, *BUGBEAR_RULES, *SECURITY_RULES, *SIMPLIFICATION_RULES,
)
WISPSY_CORE_V1 = "wispsy-core-v1"
WISPSY_CORE_V2 = "wispsy-core-v2"
QUALIFIED_CORE_RULES = (TRAILING_WHITESPACE, *RUFF_CORE_RULES)

# Versioned profiles select exact codes. Adding a rule to the catalog does
# not change the gate.
_CORE_V2_CODES = (
    "B006", "B039", "E722", "F401", "F403", "F405", "F541", "F601", "F602",
    "F631", "F632", "F634", "F811", "F821", "F822", "F823", "F841", "F842",
    "F901", "PCH001", "RUF200", "S110", "S112",
)
_RULES_BY_CODE = {rule.code: rule for rule in RULE_CATALOG}
LINT_PROFILES = {
    WISPSY_CORE_V1: QUALIFIED_CORE_RULES,
    WISPSY_CORE_V2: tuple(_RULES_BY_CODE[code] for code in _CORE_V2_CODES),
}
