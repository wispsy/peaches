"""Opt-in simplification diagnostics for selected control-flow shapes."""

import ast
from collections.abc import Iterator

from .bindings import QualifiedNames
from .rules import Finding, Rule, RuleContext


def _instance_subject(node: ast.expr, names: QualifiedNames) -> str | None:
    if not isinstance(node, ast.Call) or len(node.args) != 2 or node.keywords:
        return None
    subject, type_expression = node.args
    if not isinstance(subject, ast.Name):
        return None
    types = type_expression.elts if isinstance(type_expression, ast.Tuple) else (type_expression,)
    if all(isinstance(item, ast.Name) for item in types) and names.resolve(node.func) == "builtins.isinstance":
        return subject.id
    return None


def _repeated_isinstance(context: RuleContext) -> Iterator[Finding]:
    names = QualifiedNames(context.bindings, context.span)
    for node in ast.walk(context.tree):
        if not isinstance(node, ast.BoolOp) or not isinstance(node.op, ast.Or):
            continue
        previous = None
        for value in node.values:
            subject = _instance_subject(value, names)
            if subject is not None and subject == previous:
                yield Finding(context.span(node), f"Adjacent isinstance calls check the same name {subject!r}")
                break
            previous = subject


SIMPLIFICATION_RULES = (
    Rule("SIM101", _repeated_isinstance, requires={"tree", "bindings"}),
)
