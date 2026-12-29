"""Static checks for literal string formatting."""

import ast
import re
from collections.abc import Iterator
from string import Formatter

from .rules import Finding, RuleContext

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


def _percent_error(format_string: str) -> str | None:
    start = 0
    while (marker := format_string.find("%", start)) >= 0:
        start = marker + 1
        if format_string.startswith("(", start):
            key_end = _mapping_key_end(format_string, start + 1)
            if key_end is None:
                return "incomplete format key"
            start = key_end
        spec = _PERCENT_SPEC.match(format_string, start)
        assert spec is not None
        if any(_too_large(size) for size in spec.groups()):
            return "width/precision too big"
        if spec.end() == len(format_string):
            return "incomplete format"
        # Conversion type validation is independent of the specifier's shape.
        start = spec.end() + 1
    return None


def invalid_percent_format(context: RuleContext) -> Iterator[Finding]:
    for node in ast.walk(context.tree):
        if (
            isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod)
            and isinstance(node.left, ast.Constant) and isinstance(node.left.value, str)
            and (error := _percent_error(node.left.value))
        ):
            yield Finding(context.span(node), f"Invalid percent-format string: {error}")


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
