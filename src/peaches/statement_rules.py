"""Checks for statement shapes retained by the AST after compiler errors."""

import ast
from collections.abc import Iterator
from functools import partial

from parse_py3 import Span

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


_FUNCTION_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_LOOP_STATEMENTS = (ast.For, ast.AsyncFor, ast.While)
_YIELD_AWAIT = {ast.Yield: "yield", ast.YieldFrom: "yield from", ast.Await: "await"}


def _statement_scopes(tree: ast.Module) -> Iterator[tuple[ast.AST, bool, bool]]:
    pending = [(tree, False, False)]
    while pending:
        node, in_function, in_loop = pending.pop()
        yield node, in_function, in_loop
        outer = (in_function, in_loop)
        if isinstance(node, _FUNCTION_SCOPES):
            body = {node.body} if isinstance(node, ast.Lambda) else set(node.body)
            inner = (True, False)
        elif isinstance(node, ast.ClassDef):
            body = set(node.body)
            inner = (False, False)
        elif isinstance(node, _LOOP_STATEMENTS):
            body = set(node.body)
            inner = (in_function, True)
        else:
            body = set()
            inner = outer
        pending.extend(
            (child, *(inner if child in body else outer)) for child in ast.iter_child_nodes(node)
        )


def _control_transfer(context: RuleContext, *, code: str) -> Iterator[Finding]:
    for node, in_function, in_loop in _statement_scopes(context.parsed_tree):
        if code == "F701" and not in_loop and isinstance(node, ast.Break):
            yield Finding(context.span(node), "Break outside a loop")
        elif code == "F702" and not in_loop and isinstance(node, ast.Continue):
            yield Finding(context.span(node), "Continue outside a loop")
        elif code == "F704" and not in_function and type(node) in _YIELD_AWAIT:
            yield Finding(context.span(node), f"{_YIELD_AWAIT[type(node)]} outside a function")
        elif code == "F706" and not in_function and isinstance(node, ast.Return):
            yield Finding(context.span(node), "Return outside a function")


def _bare_except_order(context: RuleContext) -> Iterator[Finding]:
    for node in ast.walk(context.parsed_tree):
        if not isinstance(node, ast.Try):
            continue
        for handler in node.handlers[:-1]:
            if handler.type is None:
                start = context.span(handler).start
                end = context.position(start.line, start.byte_column + len("except"))
                yield Finding(Span(start, end), "Bare except must be the last handler")


STATEMENT_SCOPE_RULES = (
    *(Rule(code, partial(_control_transfer, code=code), requires={"parsed_tree"})
      for code in ("F701", "F702", "F704", "F706")),
    Rule("F707", _bare_except_order, requires={"parsed_tree"}),
)
