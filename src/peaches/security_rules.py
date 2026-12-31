"""Opt-in defensive diagnostics for selected Python constructs."""

import ast
from collections.abc import Iterator

from .bindings import QualifiedNames
from .rules import Finding, Rule, RuleContext

_BROAD = {"builtins.Exception", "builtins.BaseException"}


def _exec_calls(context: RuleContext) -> Iterator[Finding]:
    # The diagnostic identifies calls by their static spelling and binding,
    # including exec itself, which can modify the namespace at runtime.
    names = QualifiedNames(context.bindings, context.span, assume_static_namespace=True)
    for node in ast.walk(context.tree):
        if isinstance(node, ast.Call) and names.resolve(node.func) == "builtins.exec":
            yield Finding(context.span(node.func), "Call to exec runs Python code dynamically")


def _silent_handlers(context: RuleContext, statement: type[ast.stmt]) -> Iterator[Finding]:
    names = QualifiedNames(context.bindings, context.span)
    for node in ast.walk(context.tree):
        if not isinstance(node, ast.ExceptHandler) or len(node.body) != 1 or not isinstance(node.body[0], statement):
            continue
        caught = node.type
        types = caught.elts if isinstance(caught, ast.Tuple) else (caught,)
        if caught is None or any(item is not None and names.resolve(item) in _BROAD for item in types):
            yield Finding(
                context.span(node),
                f"Broad exception handler discards the exception with {statement.__name__.lower()}",
            )


def _silent_pass(context: RuleContext) -> Iterator[Finding]:
    return _silent_handlers(context, ast.Pass)


def _silent_continue(context: RuleContext) -> Iterator[Finding]:
    return _silent_handlers(context, ast.Continue)


SECURITY_RULES = (
    Rule("S102", _exec_calls, requires={"tree", "bindings"}),
    Rule("S110", _silent_pass, requires={"tree", "bindings"}),
    Rule("S112", _silent_continue, requires={"tree", "bindings"}),
)
