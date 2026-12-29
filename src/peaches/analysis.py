"""Shared source facts for one analysis run."""

import ast
import re
from collections.abc import Callable, Iterable, Iterator
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path
from typing import ClassVar, Literal

from parse_py3 import ImportSite, ParseResult, Position, Span, Token, parse

from .bindings import BindingIndex, LocatedNode, index_bindings
from .diagnostics import Diagnostic
from .discovery import SourceSelection, source_paths
from .flow import BindingAvailability, index_binding_availability
from .import_execution import ImportExecution, index_import_execution

Analysis = Literal[
    "tree", "parsed_tree", "tokens", "imports", "scope", "bindings", "import_execution",
    "binding_availability",
]
_ANALYSES = frozenset((
    "tree", "parsed_tree", "tokens", "imports", "scope", "bindings", "import_execution",
    "binding_availability",
))
_ANALYSIS_ID = r"[A-Z][A-Z0-9_-]*[0-9][A-Z0-9_-]*"
_ANALYSIS_CODE = re.compile(_ANALYSIS_ID)


def _analysis_requirements(
    requires: Iterable[Analysis], consumer: str
) -> frozenset[Analysis]:
    needed = frozenset(requires)
    if unknown := needed - _ANALYSES:
        raise ValueError(f"Unknown analyses for {consumer}: {sorted(unknown)}")
    return needed


def _compile_span(source: str, error: SyntaxError) -> Span:
    lines = re.split(r"(?<=\n)|(?<=\r)(?!\n)", source)

    def position(line: int, offset: int) -> Position:
        preceding = sum(len(item.encode("utf-8")) for item in lines[: line - 1])
        length = len(lines[line - 1].encode("utf-8")) if line <= len(lines) else 0
        column = min(max(0, offset - 1), length)
        return Position(line, column, preceding + column)

    line = error.lineno or 1
    offset = error.offset or 1
    start = position(line, offset)
    end = position(error.end_lineno or line, error.end_offset or offset)
    return Span(start, max(start, end))


def _recover_future_tree(
    parsed: ParseResult, feature_version: int | None,
) -> tuple[ast.Module | None, tuple[Token, ...]]:
    # A leading statement prevents CPython from applying the future preamble
    # during AST parsing. Keep the original syntax failure and source positions.
    prefix = "pass\n"
    recovered = parse(
        prefix + parsed.source, filename=parsed.filename, feature_version=feature_version,
    )
    tree = recovered.tree
    if tree is None:
        return None, ()
    del tree.body[0]
    ast.increment_lineno(tree, -1)

    def shift(point: Position) -> Position:
        return Position(point.line - 1, point.byte_column, point.byte_offset - len(prefix))

    tokens = tuple(
        replace(token, span=Span(shift(token.span.start), shift(token.span.end)))
        for token in recovered.tokens
        if token.span.start.line > 1
    )
    return tree, tokens


def _analyse(
    source: bytes, path: Path, feature_version: int | None,
) -> tuple[ParseResult, ast.Module | None]:
    parsed = parse(source, filename=str(path), feature_version=feature_version)
    if parsed.tree is None:
        diagnostics = []
        rejected_tree = None
        for item in parsed.diagnostics:
            if item.code == "PY001" and item.message.startswith("future feature "):
                rejected_tree, tokens = _recover_future_tree(parsed, feature_version)
                parsed = replace(parsed, tokens=tokens)
                diagnostic = Diagnostic(item.code, item.message, item.span)
            elif feature_version is not None and item.code == "PY001":
                diagnostic = Diagnostic(
                    "PY003",
                    f"Python 3.{feature_version} grammar: {item.message}",
                    item.span,
                    category="compatibility",
                    explanation="The host parser rejected this source in its approximate target grammar.",
                )
            else:
                diagnostic = Diagnostic(item.code, item.message, item.span)
            diagnostics.append(diagnostic)
        return replace(parsed, diagnostics=tuple(diagnostics)), rejected_tree
    try:
        compile(parsed.tree, str(path), "exec", dont_inherit=True)
    except SyntaxError as error:
        message = (
            error.msg if feature_version is None else f"Host compiler: {error.msg}"
        )
        diagnostic = Diagnostic("PY001", message, _compile_span(parsed.source, error))
        return replace(parsed, tree=None, imports=(), diagnostics=(diagnostic,)), parsed.tree
    return parsed, None


@dataclass(frozen=True)
class ScopeDeclaration:
    kind: str
    names: tuple[str, ...]
    span: Span


@dataclass(frozen=True)
class LexicalScope:
    kind: str
    name: str
    span: Span
    declarations: tuple[ScopeDeclaration, ...]
    children: tuple["LexicalScope", ...]


@dataclass(frozen=True)
class SourceContext:
    """Read-only source facts and an isolated AST snapshot."""

    path: str
    _parsed: ParseResult
    _rejected_tree: ast.Module | None = None
    feature_version: int | None = None

    @property
    def parsed_tree(self) -> ast.Module | None:
        """Return an isolated AST even when the host compiler rejected it."""
        return deepcopy(self._parsed.tree or self._rejected_tree)

    @property
    def source(self) -> str:
        return self._parsed.source

    @property
    def diagnostics(self) -> tuple[Diagnostic, ...]:
        return self._parsed.diagnostics

    @property
    def imports(self) -> tuple[ImportSite, ...]:
        return self._parsed.imports

    @property
    def tokens(self) -> tuple[Token, ...]:
        return self._parsed.tokens

    @property
    def tree(self) -> ast.Module | None:
        return deepcopy(self._session_tree)

    @property
    def _session_tree(self) -> ast.Module | None:
        """Give built-in analysis access to the session AST for read-only use."""
        return self._parsed.tree

    def has_same_syntax(self, other: "SourceContext") -> bool:
        return ast.dump(self._parsed.tree) == ast.dump(other._parsed.tree)

    @cached_property
    def conditional_imports(self) -> frozenset[tuple[int, int]]:
        """Return the source coordinates of imports under a structural guard."""
        return frozenset(
            (fact.span.start.line, fact.span.start.byte_column)
            for fact in self.import_execution
            if fact.conditional and fact.kind != "dynamic"
        )

    @cached_property
    def import_execution(self) -> tuple[ImportExecution, ...]:
        tree = self._session_tree
        if tree is None:
            return ()
        index = self.bindings
        assert index is not None
        return index_import_execution(tree, self.span, index)

    @cached_property
    def lines(self) -> tuple[str, ...]:
        return tuple(re.split(r"(?<=\n)|(?<=\r)(?!\n)", self.source))

    @cached_property
    def _line_offsets(self) -> tuple[int, ...]:
        offsets = [0]
        for line in self.lines:
            offsets.append(offsets[-1] + len(line.encode("utf-8")))
        return tuple(offsets)

    def position(self, line: int, byte_column: int) -> Position:
        """Build a position from a line and UTF-8 byte column."""
        if (
            not 1 <= line <= len(self.lines)
            or not 0
            <= byte_column
            <= self._line_offsets[line] - self._line_offsets[line - 1]
        ):
            raise ValueError("Position lies outside the source")
        return Position(line, byte_column, self._line_offsets[line - 1] + byte_column)

    def span(self, node: LocatedNode) -> Span:
        """Return a source span for a located node from this file."""
        if node.end_lineno is None or node.end_col_offset is None:
            raise ValueError("Expected an AST node with a complete source span")
        return Span(
            self.position(node.lineno, node.col_offset),
            self.position(node.end_lineno, node.end_col_offset),
        )

    @cached_property
    def bindings(self) -> BindingIndex | None:
        """Return the file's lexical binding facts when compilation succeeded."""
        if self._parsed.tree is None:
            return None
        end = self.position(len(self.lines), len(self.lines[-1].encode("utf-8")))
        return index_bindings(
            self._parsed.tree, self.span, Span(self.position(1, 0), end)
        )

    @cached_property
    def binding_availability(self) -> tuple[BindingAvailability, ...]:
        tree = self._session_tree
        index = self.bindings
        if tree is None or index is None:
            return ()
        return index_binding_availability(tree, self.span, index)

    @cached_property
    def scope(self) -> LexicalScope | None:
        if self._parsed.tree is None:
            return None
        start = self.position(1, 0)
        end = self.position(len(self.lines), len(self.lines[-1].encode("utf-8")))
        visitor = _ScopeVisitor(self)
        visitor.visit(self._parsed.tree)
        return LexicalScope(
            "module",
            self.path,
            Span(start, end),
            tuple(visitor.declarations),
            tuple(visitor.children),
        )


@dataclass(frozen=True)
class _AnalysisContext:
    _source: SourceContext
    _requires: frozenset[Analysis]
    _consumer: ClassVar[str]
    _error_type: ClassVar[type[RuntimeError]]

    @property
    def feature_version(self) -> int | None:
        """The requested Python minor version, if the caller specified one."""
        return self._source.feature_version

    @property
    def source(self) -> str:
        return self._source.source

    @property
    def path(self) -> str:
        return self._source.path

    @property
    def lines(self) -> tuple[str, ...]:
        return self._source.lines

    def span(self, node: LocatedNode) -> Span:
        return self._source.span(node)

    def position(self, line: int, byte_column: int):
        return self._source.position(line, byte_column)

    def _require(self, name: Analysis) -> None:
        if name not in self._requires:
            raise self._error_type(
                f"{self._consumer} must declare the {name!r} analysis"
            )

    @property
    def tree(self) -> ast.Module:
        self._require("tree")
        tree = self._source.tree
        assert tree is not None
        return tree

    @property
    def parsed_tree(self) -> ast.Module:
        self._require("parsed_tree")
        tree = self._source.parsed_tree
        assert tree is not None
        return tree

    @property
    def tokens(self) -> tuple[Token, ...]:
        self._require("tokens")
        return self._source.tokens

    @property
    def imports(self) -> tuple[ImportSite, ...]:
        self._require("imports")
        return self._source.imports

    @property
    def import_execution(self) -> tuple[ImportExecution, ...]:
        self._require("import_execution")
        return self._source.import_execution

    @property
    def binding_availability(self) -> tuple[BindingAvailability, ...]:
        self._require("binding_availability")
        return self._source.binding_availability

    @property
    def scope(self) -> LexicalScope:
        self._require("scope")
        scope = self._source.scope
        assert scope is not None
        return scope

    @property
    def bindings(self) -> BindingIndex:
        self._require("bindings")
        bindings = self._source.bindings
        assert bindings is not None
        return bindings


class _ScopeVisitor(ast.NodeVisitor):
    def __init__(self, context: SourceContext):
        self.context = context
        self.declarations: list[ScopeDeclaration] = []
        self.children: list[LexicalScope] = []

    def _scope(self, kind, name, node, body):
        child = _ScopeVisitor(self.context)
        for item in body:
            child.visit(item)
        self.children.append(
            LexicalScope(
                kind,
                name,
                self.context.span(node),
                tuple(child.declarations),
                tuple(child.children),
            )
        )

    def visit_FunctionDef(self, node):
        self.visit(node.args)
        for expression in node.decorator_list:
            self.visit(expression)
        if node.returns:
            self.visit(node.returns)
        self._scope("function", node.name, node, node.body)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        for expression in [*node.decorator_list, *node.bases, *node.keywords]:
            self.visit(expression)
        self._scope("class", node.name, node, node.body)

    def visit_Lambda(self, node):
        self.visit(node.args)
        self._scope("lambda", "<lambda>", node, (node.body,))

    def _comprehension(self, node):
        first, *rest = node.generators
        self.visit(first.iter)
        values = (
            (node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,)
        )
        body = (first.target, *first.ifs, *rest, *values)
        self._scope("comprehension", "<comprehension>", node, body)

    visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = (
        _comprehension
    )

    def visit_Global(self, node):
        self.declarations.append(
            ScopeDeclaration("global", tuple(node.names), self.context.span(node))
        )

    def visit_Nonlocal(self, node):
        self.declarations.append(
            ScopeDeclaration("nonlocal", tuple(node.names), self.context.span(node))
        )


def analyse_source(
    path: Path, source: bytes, feature_version: int | None
) -> SourceContext:
    parsed, rejected_tree = _analyse(source, path, feature_version)
    return SourceContext(path.as_posix(), parsed, rejected_tree, feature_version)


class AnalysisSession:
    """Own one deterministic pass over the selected files."""

    def __init__(self, selection: SourceSelection, target: Callable[[Path], int | None] | None = None):
        self.selection = selection
        self._target = target
        self._paths = self._ordered_paths()

    def _ordered_paths(self) -> Iterator[Path]:
        yield from sorted(source_paths(self.selection))

    def _read(self, path: Path) -> tuple[bytes, SourceContext]:
        raw = path.read_bytes()
        feature_version = self.selection.feature_version if self._target is None else self._target(path)
        return raw, analyse_source(path, raw, feature_version)

    def files(self) -> Iterator[SourceContext]:
        """Yield contexts that consumers can drop after extracting their facts."""
        for path in self._paths:
            yield self._read(path)[1]

    def files_for_editing(self) -> Iterator[tuple[Path, bytes, SourceContext]]:
        """Yield the original bytes with their parsed context for edit validation."""
        for path in self._paths:
            raw, context = self._read(path)
            yield path, raw, context
