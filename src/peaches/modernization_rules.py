"""Opt-in version-aware and stub-specific diagnostics."""

import ast
import sys
from collections.abc import Iterator

from .bindings import QualifiedNames
from .rules import Finding, Rule, RuleContext


def _utc_alias(context: RuleContext) -> Iterator[Finding]:
    if (context.feature_version or sys.version_info.minor) < 11:
        return
    names = QualifiedNames(context.bindings, context.span)
    for node in ast.walk(context.tree):
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load) and names.resolve(node) == "datetime.timezone.utc":
            yield Finding(context.span(node), "Use datetime.UTC for the UTC timezone singleton")


def _typing_text(context: RuleContext) -> Iterator[Finding]:
    names = QualifiedNames(context.bindings, context.span, include_annotations=True)
    for node in ast.walk(context.tree):
        if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load):
            qualified = names.resolve(node)
            if qualified in {"typing.Text", "typing_extensions.Text"}:
                yield Finding(context.span(node), f"{qualified} is a deprecated alias for str")


UP017 = Rule("UP017", _utc_alias, category="style", requires={"tree", "bindings"})
UP019 = Rule("UP019", _typing_text, category="style", requires={"tree", "bindings"})
