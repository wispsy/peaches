"""Checks for statement shapes retained by the AST after compiler errors."""

import ast
from collections.abc import Iterator
from functools import partial

from .rules import Finding, Rule, RuleContext


def _starred_assignment(context: RuleContext, *, code: str) -> Iterator[Finding]:
    for node in ast.walk(context.parsed_tree):
        if not isinstance(node, (ast.List, ast.Tuple)) or not isinstance(node.ctx, ast.Store):
            continue
        stars = [index for index, item in enumerate(node.elts) if isinstance(item, ast.Starred)]
        if code == "F622" and len(stars) > 1:
            yield Finding(context.span(node), "Multiple starred expressions in the same assignment target")
        if code == "F621" and len(stars) == 1:
            before = stars[0]
            after = len(node.elts) - before - 1
            if before >= 1 << 8 or after >= 1 << 24:
                yield Finding(context.span(node), "Too many expressions in star-unpacking assignment")


STARRED_ASSIGNMENT_RULES = tuple(
    Rule(code, partial(_starred_assignment, code=code), requires={"parsed_tree"})
    for code in ("F621", "F622")
)
