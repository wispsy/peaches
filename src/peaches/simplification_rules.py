"""Opt-in simplification diagnostics for control flow and boolean expressions."""

import ast
from collections.abc import Iterable, Iterator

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


def _nested_conditions(context: RuleContext) -> Iterator[Finding]:
    for node in ast.walk(context.tree):
        if not isinstance(node, ast.If) or node.orelse or len(node.body) != 1:
            continue
        inner = node.body[0]
        if isinstance(inner, ast.If) and not inner.orelse:
            yield Finding(context.span(node), "Nested conditions can use a single if statement")


def _returned_bool(body: list[ast.stmt]) -> bool | None:
    if len(body) == 1 and isinstance(body[0], ast.Return):
        value = body[0].value
        if isinstance(value, ast.Constant) and isinstance(value.value, bool):
            return value.value
    return None


def _redundant_boolean_returns(context: RuleContext) -> Iterator[Finding]:
    for parent in ast.walk(context.tree):
        for _, children in ast.iter_fields(parent):
            if not isinstance(children, list):
                continue
            for index, node in enumerate(children):
                if not isinstance(node, ast.If) or (success := _returned_bool(node.body)) is None:
                    continue
                otherwise = node.orelse or children[index + 1:index + 2]
                if _returned_bool(otherwise) is (not success):
                    yield Finding(context.span(node), "Return the condition as a boolean instead of branching")


def _truth_tests(node: ast.AST) -> Iterable[ast.expr]:
    if isinstance(node, (ast.If, ast.While, ast.IfExp, ast.Assert)):
        yield node.test
    elif isinstance(node, ast.comprehension):
        yield from node.ifs
    elif isinstance(node, ast.match_case) and node.guard is not None:
        yield node.guard


def _double_negation(context: RuleContext) -> Iterator[Finding]:
    for node in ast.walk(context.tree):
        for test in _truth_tests(node):
            match test:
                case ast.UnaryOp(op=ast.Not(), operand=ast.UnaryOp(op=ast.Not())):
                    yield Finding(context.span(test), "Double negation is redundant in a truth test")


def _boolean_conditionals(context: RuleContext, truthy: bool) -> Iterator[ast.IfExp]:
    for node in ast.walk(context.tree):
        if (
            isinstance(node, ast.IfExp)
            and isinstance(node.body, ast.Constant)
            and node.body.value is truthy
            and isinstance(node.orelse, ast.Constant)
            and node.orelse.value is (not truthy)
        ):
            yield node


def _boolean_coercion(context: RuleContext) -> Iterator[Finding]:
    for node in _boolean_conditionals(context, True):
        yield Finding(context.span(node), "Conditional expression converts its test to a boolean")


def _negated_conditional(context: RuleContext) -> Iterator[Finding]:
    for node in _boolean_conditionals(context, False):
        yield Finding(context.span(node), "Conditional expression can negate its test directly")


SIMPLIFICATION_RULES = (
    Rule("SIM101", _repeated_isinstance, requires={"tree", "bindings"}),
    Rule("SIM102", _nested_conditions, requires={"tree"}),
    Rule("SIM103", _redundant_boolean_returns, requires={"tree"}),
    Rule("SIM208", _double_negation, requires={"tree"}),
    Rule("SIM210", _boolean_coercion, requires={"tree"}),
    Rule("SIM211", _negated_conditional, requires={"tree"}),
)
