"""Opt-in diagnostics for confirmed calls in an asynchronous function."""

import ast
from collections.abc import Iterator

from .bindings import QualifiedNames
from .rules import Finding, Rule, RuleContext


def _async_nodes(node: ast.AST, active: bool = False) -> Iterator[ast.AST]:
    """Follow evaluation contexts, including eagerly evaluated definition defaults."""
    if active:
        yield node
    match node:
        case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda():
            if active:
                decorators = () if isinstance(node, ast.Lambda) else node.decorator_list
                for expression in (*decorators, *node.args.defaults, *node.args.kw_defaults):
                    if expression is not None:
                        yield from _async_nodes(expression, active)
            body = (node.body,) if isinstance(node, ast.Lambda) else node.body
            for child in body:
                yield from _async_nodes(child, isinstance(node, ast.AsyncFunctionDef))
        case ast.GeneratorExp(generators=[first, *_]):
            yield from _async_nodes(first.iter, active)
        case ast.AnnAssign(target=target, value=value):
            if value is not None:
                yield from _async_nodes(target, active)
                yield from _async_nodes(value, active)
        case ast.TypeAlias() | ast.type_param():
            return
        case _:
            for child in ast.iter_child_nodes(node):
                yield from _async_nodes(child, active)


def _blocking_sleep(context: RuleContext) -> Iterator[Finding]:
    names = QualifiedNames(context.bindings, context.span)
    for node in _async_nodes(context.tree):
        if isinstance(node, ast.Call) and names.resolve(node.func) == "time.sleep":
            yield Finding(context.span(node.func), "Blocking time.sleep call in an async function")


ASYNC_RULES = (Rule("ASYNC251", _blocking_sleep, requires={"tree", "bindings"}),)
