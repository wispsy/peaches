"""Read-only checks for mutable defaults evaluated once."""

import ast
from collections.abc import Iterator

from .bindings import QualifiedNames
from .rules import Finding, Rule, RuleContext

_MUTABLE_EXPRESSIONS = (ast.List, ast.Set, ast.Dict, ast.ListComp, ast.SetComp, ast.DictComp)
_MUTABLE_CALLS = {
    "builtins.dict", "builtins.list", "builtins.set", "collections.Counter",
    "collections.OrderedDict", "collections.defaultdict", "collections.deque",
}

def _mutable(expression: ast.expr, names: QualifiedNames) -> bool:
    return isinstance(expression, _MUTABLE_EXPRESSIONS) or (
        isinstance(expression, ast.Call) and names.resolve(expression.func) in _MUTABLE_CALLS
    )


def _mutable_argument_defaults(context: RuleContext) -> Iterator[Finding]:
    if context.path.endswith(".pyi"):
        return
    names = QualifiedNames(context.bindings, context.span)
    for node in ast.walk(context.tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        args = node.args
        for default in (*args.defaults, *args.kw_defaults):
            if default is not None and _mutable(default, names):
                yield Finding(context.span(default), "Mutable argument default is shared across function calls")


def _mutable_context_defaults(context: RuleContext) -> Iterator[Finding]:
    names = QualifiedNames(context.bindings, context.span)
    for node in ast.walk(context.tree):
        if isinstance(node, ast.Call) and names.resolve(node.func) == "contextvars.ContextVar":
            for keyword in node.keywords:
                if keyword.arg == "default" and _mutable(keyword.value, names):
                    yield Finding(context.span(keyword.value), "Mutable ContextVar default is shared across contexts")


BUGBEAR_RULES = (
    Rule("B006", _mutable_argument_defaults, requires={"tree", "bindings"}),
    Rule("B039", _mutable_context_defaults, requires={"tree", "bindings"}),
)
