"""Static checks for literal string formatting."""

import ast
import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import partial
from string import Formatter

from .rules import Finding, Rule, RuleContext

_PERCENT_SPEC = re.compile(r"[-+#0 ]*([0-9]+|\*)?(?:\.([0-9]+|\*)?)?[hlL]?")
_MAX_PERCENT_SIZE = "2147483647"
_FORMATTER = Formatter()
_FIELD_NAME = re.compile(r"[^.\[]*(?:\.[^.\[]+|\[[^\]]+\])*")


def _mapping_key_end(format_string: str, start: int) -> int | None:
    depth = 1
    for position in range(start, len(format_string)):
        character = format_string[position]
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if not depth:
                return position + 1
    return None


def _too_large(size: str | None) -> bool:
    if not size or size == "*":
        return False
    digits = size.lstrip("0")
    return len(digits) > len(_MAX_PERCENT_SIZE) or (
        len(digits) == len(_MAX_PERCENT_SIZE) and digits > _MAX_PERCENT_SIZE
    )


@dataclass(frozen=True)
class _PercentField:
    key: str | None
    stars: int
    conversion: str


def _percent_fields(format_string: str) -> tuple[list[_PercentField], str | None]:
    fields = []
    start = 0
    while (marker := format_string.find("%", start)) >= 0:
        start = marker + 1
        if format_string.startswith("%", start):
            start += 1
            continue
        key = None
        if format_string.startswith("(", start):
            key_end = _mapping_key_end(format_string, start + 1)
            if key_end is None:
                return fields, "incomplete format key"
            key = format_string[start + 1:key_end - 1]
            start = key_end
        spec = _PERCENT_SPEC.match(format_string, start)
        assert spec is not None
        sizes = spec.groups()
        if any(_too_large(size) for size in sizes):
            return fields, "width/precision too big"
        if spec.end() == len(format_string):
            return fields, "incomplete format"
        fields.append(_PercentField(key, sizes.count("*"), format_string[spec.end()]))
        start = spec.end() + 1
    return fields, None


def _percent_problems(text: str, operands: ast.expr) -> Iterator[tuple[str, str]]:
    fields, error = _percent_fields(text)
    if error:
        yield "F501", f"Invalid percent-format string: {error}"
        return
    if unsupported := next((field.conversion for field in fields if field.conversion not in "diouxXeEfFgGcrsa"), None):
        yield "F509", f"Unsupported percent-format character {unsupported!r}"
        return

    named = {field.key for field in fields if field.key is not None}
    stars = sum(field.stars for field in fields)
    positional = len(fields) - sum(field.key is not None for field in fields) + stars

    if named and isinstance(operands, (ast.List, ast.Tuple)):
        yield "F502", "Percent-format string expects a mapping"
    if named and positional:
        yield "F506", "Percent-format string mixes positional and named placeholders"

    if isinstance(operands, ast.Dict):
        if stars:
            yield "F508", "Percent-format star width or precision requires a tuple"
        if not named and positional > 1:
            yield "F503", "Percent-format string expects positional substitutions"
        if named and not positional and None not in operands.keys:
            keys = {
                key.value for key in operands.keys
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            }
            if unused := keys - named:
                yield "F504", f"Unused percent-format mapping keys: {', '.join(sorted(unused))}"
            if all(isinstance(key, ast.Constant) for key in operands.keys) and (missing := named - keys):
                yield "F505", f"Missing percent-format mapping keys: {', '.join(sorted(missing))}"

    if not named:
        count = 1 if positional > 1 and isinstance(operands, ast.Dict) else _substitutions(operands)
        if count is not None and count != positional:
            yield "F507", f"Percent-format string expects {positional} substitutions, received {count}"


def _substitutions(operands: ast.expr) -> int | None:
    if isinstance(operands, ast.Tuple):
        if not any(isinstance(item, ast.Starred) for item in operands.elts):
            return len(operands.elts)
    elif isinstance(operands, (ast.Constant, ast.List, ast.Set, ast.JoinedStr, ast.ListComp, ast.SetComp)):
        return 1
    return None


def _percent_format(context: RuleContext, *, code: str) -> Iterator[Finding]:
    for node in ast.walk(context.tree):
        if (
            isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod)
            and isinstance(node.left, ast.Constant) and isinstance(node.left.value, str)
        ):
            for issue, message in _percent_problems(node.left.value, node.right):
                if issue == code:
                    yield Finding(context.span(node), message)


PERCENT_FORMAT_RULES = tuple(
    Rule(code, partial(_percent_format, code=code), requires={"tree"})
    for code in ("F501", "F502", "F503", "F504", "F505", "F506", "F507", "F508", "F509")
)


def _brace_error(format_string: str, depth: int = 0) -> str | None:
    try:
        for _, field, spec, _ in _FORMATTER.parse(format_string):
            if field is None:
                continue
            if depth > 1:
                return "replacement fields are nested too deeply"
            if not _FIELD_NAME.fullmatch(field):
                return "invalid attribute or index in a replacement field"
            if spec and (error := _brace_error(spec, depth + 1)):
                return error
    except ValueError as error:
        return str(error)
    return None


def invalid_brace_format(context: RuleContext) -> Iterator[Finding]:
    for node in ast.walk(context.tree):
        if (
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "format"
            and isinstance(node.func.value, ast.Constant) and isinstance(node.func.value.value, str)
            and (error := _brace_error(node.func.value.value))
        ):
            yield Finding(context.span(node), f"Invalid brace-format string: {error}")
