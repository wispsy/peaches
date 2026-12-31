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


UP017 = Rule("UP017", _utc_alias, category="style", requires={"tree", "bindings"})
