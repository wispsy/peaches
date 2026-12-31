"""Read-only import ordering diagnostics for module-level blocks."""

import ast
import re
import sys
from collections.abc import Callable, Iterator
from functools import cache
from itertools import groupby, pairwise

from parse_py3 import Span

from .rules import Finding, Rule, RuleContext


def _natural_key(name: str) -> tuple[str | int, ...]:
    return tuple(
        int(part) if index % 2 else part
        for index, part in enumerate(re.split(r"([0-9]+)", name.casefold()))
    )


def _member_key(alias: ast.alias) -> tuple:
    name = alias.name
    kind = 0 if len(name) > 1 and name.isupper() else 1 if name[0].isupper() else 2
    return kind, _natural_key(name), _natural_key(alias.asname or "")


def _section(node: ast.Import | ast.ImportFrom, first_party: Callable[[str], bool]) -> int:
    if isinstance(node, ast.ImportFrom):
        if node.level:
            return 4
        if node.module == "__future__":
            return 0
        module = node.module or ""
    else:
        module = node.names[0].name
    top_level = module.partition(".")[0]
    if top_level in sys.stdlib_module_names:
        return 1
    return 3 if first_party(top_level) else 2


def _statement_key(node: ast.Import | ast.ImportFrom, section: int) -> tuple:
    first = node.names[0]
    if isinstance(node, ast.Import):
        return section, 0, _natural_key(first.name), _natural_key(first.asname or "")
    return section, 1, -node.level, _natural_key(node.module or ""), bool(first.asname), _member_key(first)


def _ordered(block: list[ast.Import | ast.ImportFrom], sections: list[int]) -> bool:
    for node in block:
        if len(node.names) < 2:
            continue
        if isinstance(node, ast.Import) or any(name.asname for name in node.names):
            return False
        if node.names != sorted(node.names, key=_member_key):
            return False
    keys = [_statement_key(node, section) for node, section in zip(block, sections, strict=True)]
    return keys == sorted(keys) and all(
        right.lineno - left.end_lineno == 1 + (before != after)
        for (left, right), (before, after) in zip(pairwise(block), pairwise(sections), strict=True)
    )


def _whole_line(context: RuleContext, node: ast.Import | ast.ImportFrom) -> bool:
    if node.col_offset:
        return False
    tail = context.lines[node.end_lineno - 1].encode("utf-8")[node.end_col_offset:]
    return not tail.strip()


def _import_order(context: RuleContext) -> Iterator[Finding]:
    comments = {token.span.start.line: token.text for token in context.tokens if token.kind == "COMMENT"}
    if any(re.search(r"\bisort:\s*(?:off|skip_file)\b", comment) for comment in comments.values()):
        return

    @cache
    def first_party(module: str) -> bool:
        return any(
            (root / relative).is_file()
            for root in context.source_roots
            for relative in (f"{module}.py", f"{module}.pyi", f"{module}/__init__.py", f"{module}/__init__.pyi")
        )

    for imports, statements in groupby(context.tree.body, lambda node: isinstance(node, (ast.Import, ast.ImportFrom))):
        if not imports:
            continue
        block = list(statements)
        if any(line in comments for line in range(block[0].lineno, block[-1].end_lineno + 1)):
            continue
        if any(not _whole_line(context, node) or any(name.name == "*" for name in node.names) for node in block):
            continue
        if not _ordered(block, [_section(node, first_party) for node in block]):
            span = Span(context.span(block[0]).start, context.span(block[-1]).end)
            yield Finding(span, "Import block is out of order or has inconsistent group spacing")


I001 = Rule("I001", _import_order, category="style", requires={"tree", "tokens"})
