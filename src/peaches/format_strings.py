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
_FIELD_NAME = re.compile(r"([^.\[]*)(?:\.[^.\[]+|\[[^\]]+\])*")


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


def _brace_fields(format_string: str, depth: int = 0) -> Iterator[str]:
    for _, field, spec, _ in _FORMATTER.parse(format_string):
        if field is None:
            continue
        if depth > 1:
            raise ValueError("replacement fields are nested too deeply")
        match = _FIELD_NAME.fullmatch(field)
        if not match:
            raise ValueError("invalid attribute or index in a replacement field")
        yield match[1]
        if spec:
            yield from _brace_fields(spec, depth + 1)


def _brace_problems(text: str, call: ast.Call) -> Iterator[tuple[str, str]]:
    try:
        fields = tuple(_brace_fields(text))
    except ValueError as error:
        yield "F521", f"Invalid brace-format string: {error}"
        return

    automatic = fields.count("")
    manual = {field for field in fields if field.isdecimal()}
    if automatic and manual:
        yield "F525", "Brace-format string mixes automatic and manual numbering"
        return
    names = {field for field in fields if field and field not in manual}
    try:
        positions = {int(field) for field in manual} if manual else set(range(automatic))
    except ValueError:
        yield "F521", "Invalid brace-format string: replacement field number is too large"
        return

    missing = []
    leading = next(
        (index for index, arg in enumerate(call.args) if isinstance(arg, ast.Starred)),
        len(call.args),
    )
    extra_positions = sorted(set(range(leading)) - positions)
    if extra_positions:
        unused = ", ".join(map(str, extra_positions))
        yield "F523", f"Unused brace-format positions: {unused}"
    if leading == len(call.args):
        missing.extend(str(index) for index in sorted(positions) if index >= leading)

    keywords = {arg.arg for arg in call.keywords}
    if None not in keywords:
        if extra_names := keywords - names:
            yield "F522", f"Unused brace-format keyword arguments: {', '.join(sorted(extra_names))}"
        missing.extend(sorted(names - keywords))
    if missing:
        yield "F524", f"Missing brace-format arguments: {', '.join(missing)}"


def _brace_format(context: RuleContext, *, code: str) -> Iterator[Finding]:
    for node in ast.walk(context.tree):
        if (
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "format"
            and isinstance(node.func.value, ast.Constant) and isinstance(node.func.value.value, str)
        ):
            for issue, message in _brace_problems(node.func.value.value, node):
                if issue == code:
                    yield Finding(context.span(node), message)


BRACE_FORMAT_RULES = tuple(
    Rule(code, partial(_brace_format, code=code), requires={"tree"})
    for code in ("F521", "F522", "F523", "F524", "F525")
)
