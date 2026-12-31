"""Opt-in Bugbear diagnostics."""

import ast
import keyword
import unicodedata
from collections import defaultdict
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


def _exception_tuples(context: RuleContext) -> Iterator[tuple[ast.ExceptHandler, ast.Tuple]]:
    for node in ast.walk(context.tree):
        if isinstance(node, ast.ExceptHandler) and isinstance(node.type, ast.Tuple):
            yield node, node.type


def _singleton_exception_tuple(context: RuleContext) -> Iterator[Finding]:
    for _, exceptions in _exception_tuples(context):
        if len(exceptions.elts) == 1 and not isinstance(exceptions.elts[0], ast.Starred):
            yield Finding(context.span(exceptions), "Redundant one-element tuple in exception handler")


def _duplicate_exceptions(context: RuleContext) -> Iterator[Finding]:
    for _, exceptions in _exception_tuples(context):
        if not all(isinstance(item, ast.Name) for item in exceptions.elts):
            continue
        seen = set()
        duplicates = set()
        for item in exceptions.elts:
            if item.id in seen:
                duplicates.add(item.id)
            seen.add(item.id)
        if duplicates:
            names = ", ".join(sorted(duplicates))
            yield Finding(context.span(exceptions), f"Duplicate exception names in handler: {names}")


def _empty_exception_tuple(context: RuleContext) -> Iterator[Finding]:
    for handler, exceptions in _exception_tuples(context):
        if not exceptions.elts:
            yield Finding(context.span(handler), "Empty exception tuple never catches an exception")


def _loop_captures(context: RuleContext) -> Iterator[Finding]:
    loops = []
    immediate_lambdas = set()
    for node in ast.walk(context.tree):
        if isinstance(node, (ast.For, ast.AsyncFor)):
            loops.append(node)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Lambda):
            if not any(isinstance(item, (ast.Yield, ast.YieldFrom)) for item in ast.walk(node.func.body)):
                immediate_lambdas.add(context.span(node.func))

    scopes = context.bindings.scopes
    captures = defaultdict(list)
    for read in context.bindings.references:
        scope = scopes[read.scope]
        if (
            scope.kind in {"function", "lambda"}
            and scope.span not in immediate_lambdas
            and read.owner is not None
            and read.owner != read.scope
        ):
            captures[scope.parent, read.owner, read.name].append((scope.span.start, read.span))

    targets = {site.span: site for site in context.bindings.declarations if site.loop_target}
    reported = set()
    for loop in loops:
        start = context.span(loop.iter).end
        end = context.span(loop.body[-1]).end
        for node in ast.walk(loop.target):
            if not isinstance(node, ast.Name) or not isinstance(node.ctx, ast.Store):
                continue
            site = targets.get(context.span(node))
            if site is None or site.owner is None:
                continue
            for defined, read in captures[site.scope, site.owner, site.name]:
                if start <= defined < end and read not in reported:
                    reported.add(read)
                    yield Finding(read, f"Function reads loop variable {site.name!r} without binding it")


BUGBEAR_RULES = (
    Rule("B006", _mutable_argument_defaults, requires={"tree", "bindings"}),
    Rule("B009", _literal_getattr, requires={"tree", "bindings"}),
    Rule("B010", _literal_setattr, requires={"tree", "bindings"}),
    Rule("B013", _singleton_exception_tuple, requires={"tree"}),
    Rule("B014", _duplicate_exceptions, requires={"tree"}),
    Rule("B023", _loop_captures, requires={"tree", "bindings"}),
    Rule("B029", _empty_exception_tuple, requires={"tree"}),
    Rule("B039", _mutable_context_defaults, requires={"tree", "bindings"}),
)
