"""Opt-in Bugbear diagnostics."""

import ast
import keyword
import unicodedata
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


def _literal_attribute_calls(context: RuleContext, function: str, arity: int) -> Iterator[Finding]:
    names = QualifiedNames(context.bindings, context.span)
    for node in ast.walk(context.tree):
        if not isinstance(node, ast.Call) or len(node.args) != arity or node.keywords:
            continue
        if any(isinstance(argument, ast.Starred) for argument in node.args):
            continue
        attribute = node.args[1]
        if not isinstance(attribute, ast.Constant) or not isinstance(attribute.value, str):
            continue
        name = attribute.value
        if (
            not name.isidentifier()
            or keyword.iskeyword(name)
            or unicodedata.normalize("NFKC", name) != name
            or (name.startswith("__") and not name.endswith("__"))
        ):
            continue
        if names.resolve(node.func) == f"builtins.{function}":
            yield Finding(context.span(node), f"{function} uses a constant attribute name {name!r}")


def _literal_getattr(context: RuleContext) -> Iterator[Finding]:
    return _literal_attribute_calls(context, "getattr", 2)


def _literal_setattr(context: RuleContext) -> Iterator[Finding]:
    return _literal_attribute_calls(context, "setattr", 3)


BUGBEAR_RULES = (
    Rule("B006", _mutable_argument_defaults, requires={"tree", "bindings"}),
    Rule("B009", _literal_getattr, requires={"tree", "bindings"}),
    Rule("B010", _literal_setattr, requires={"tree", "bindings"}),
    Rule("B039", _mutable_context_defaults, requires={"tree", "bindings"}),
)
