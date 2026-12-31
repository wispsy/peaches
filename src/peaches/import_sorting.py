"""Read-only import ordering diagnostics for module-level blocks."""

import ast
import re
import sys
from collections.abc import Callable, Iterator
from functools import cache
from itertools import groupby, pairwise

from parse_py3 import Span

from .bindings import QualifiedNames
from .rules import Finding, Rule, RuleContext

_DIRECTIVE = re.compile(r"#\s*(?:ruff:\s*)?isort:\s*(off|on|skip_file|skip|split)\b")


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


def _ordered(block: list[ast.Import | ast.ImportFrom], sections: list[int], starts: list[int]) -> bool:
    for node in block:
        if len(node.names) < 2:
            continue
        if isinstance(node, ast.Import) or any(name.asname for name in node.names):
            return False
        if node.names != sorted(node.names, key=_member_key):
            return False
    keys = [_statement_key(node, section) for node, section in zip(block, sections, strict=True)]
    return keys == sorted(keys) and all(
        start - left.end_lineno == 1 + (before != after)
        for left, start, (before, after) in zip(block[:-1], starts[1:], pairwise(sections), strict=True)
    )


def _whole_line(context: RuleContext, node: ast.Import | ast.ImportFrom) -> bool:
    head = context.lines[node.lineno - 1].encode("utf-8")[:node.col_offset]
    if head.strip():
        return False
    tail = context.lines[node.end_lineno - 1].encode("utf-8")[node.end_col_offset:]
    return not tail.strip()


def _protected_lines(context, directives):
    protected = set()
    disabled = False
    for line in range(1, len(context.lines) + 1):
        directive = directives.get(line)
        if directive == "off":
            disabled = True
        elif directive == "on":
            disabled = False
        if disabled or directive == "skip":
            protected.add(line)
    return protected


def _import_blocks(context, suite, lines_with_comments, directives, protected):
    for imports, run in groupby(suite, lambda node: isinstance(node, (ast.Import, ast.ImportFrom))):
        if not imports:
            continue
        block = []
        starts = []
        for node in run:
            statement_lines = range(node.lineno, node.end_lineno + 1)
            standalone = (
                _whole_line(context, node)
                and not any(line in protected or line in lines_with_comments for line in statement_lines)
                and not any(alias.name == "*" for alias in node.names)
            )
            start = node.lineno
            if block:
                gap = range(block[-1].end_lineno + 1, node.lineno)
                while start - 1 in gap and start - 1 in lines_with_comments and start - 1 not in directives:
                    start -= 1
                barrier = any(line in directives or line in lines_with_comments and line < start for line in gap)
                if not standalone or barrier:
                    yield block, starts
                    block, starts = [], []
            if standalone:
                block.append(node)
                starts.append(start)
        if block:
            yield block, starts


def _import_order(context: RuleContext) -> Iterator[Finding]:
    comments = {token.span.start.line: token.text for token in context.tokens if token.kind == "COMMENT"}
    directives = {line: match[1] for line, text in comments.items() if (match := _DIRECTIVE.match(text))}
    if "skip_file" in directives.values():
        return
    protected = _protected_lines(context, directives)

    @cache
    def first_party(module: str) -> bool:
        return any(
            (root / module).is_dir() or (root / f"{module}.py").is_file()
            or (root / f"{module}.pyi").is_file()
            for root in context.source_roots
        )

    tree = context.tree
    suites = [tree.body]
    if guards := [node for node in tree.body if isinstance(node, ast.If)]:
        names = QualifiedNames(context.bindings, context.span)
        suites.extend(node.body for node in guards if names.resolve(node.test) == "typing.TYPE_CHECKING")
    for suite in suites:
        for block, starts in _import_blocks(context, suite, comments, directives, protected):
            if not _ordered(block, [_section(node, first_party) for node in block], starts):
                span = Span(context.span(block[0]).start, context.span(block[-1]).end)
                yield Finding(span, "Import block is out of order or has inconsistent group spacing")


I001 = Rule("I001", _import_order, category="style", requires={"tree", "tokens", "bindings"})
