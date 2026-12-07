"""Immutable declaration sites and lexical name lookups for a Python file."""

import ast
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, replace

from parse_py3 import Span

LocatedNode = (
    ast.stmt
    | ast.expr
    | ast.alias
    | ast.arg
    | ast.excepthandler
    | ast.pattern
    | ast.type_param
)


@dataclass(frozen=True)
class BindingScope:
    id: int
    parent: int | None
    kind: str
    name: str
    span: Span


@dataclass(frozen=True)
class Declaration:
    name: str
    kind: str
    span: Span
    scope: int
    owner: int | None


@dataclass(frozen=True)
class Binding:
    name: str
    scope: int
    declarations: tuple[Declaration, ...]


@dataclass(frozen=True)
class Reference:
    """A source name read and its lexical lookup scope, when modeled."""

    name: str
    span: Span
    scope: int
    owner: int | None


@dataclass(frozen=True)
class BindingIndex:
    scopes: tuple[BindingScope, ...]
    declarations: tuple[Declaration, ...]
    bindings: tuple[Binding, ...]
    references: tuple[Reference, ...] = ()


def index_bindings(
    tree: ast.Module, span: Callable[[LocatedNode], Span], module_span: Span
) -> BindingIndex:
    visitor = _BindingVisitor(span, module_span)
    visitor.visit(tree)
    return visitor.index()


class _BindingVisitor(ast.NodeVisitor):
    def __init__(self, span: Callable[[LocatedNode], Span], module_span: Span):
        self.span = span
        self.scope = 0
        self.mangles_private_names = False
        self.type_parameters: frozenset[str] = frozenset()
        self.scopes = [BindingScope(0, None, "module", "<module>", module_span)]
        self.sites: list[Declaration] = []
        self.reads: list[Reference] = []

    def _mangles(self, name):
        return (
            self.mangles_private_names
            and name.startswith("__")
            and not name.endswith("__")
        )

    def _declare(self, name, kind, node, *, scope=None):
        owner = self.scope if scope is None else scope
        if kind in {"wildcard_import", "type_parameter"} or self._mangles(name):
            owner = None
        self.sites.append(Declaration(name, kind, self.span(node), self.scope, owner))

    def _read(self, node):
        uncertain = self._mangles(node.id) or node.id in self.type_parameters
        self.reads.append(
            Reference(
                node.id, self.span(node), self.scope, None if uncertain else self.scope
            )
        )

    def _nested(self, node, kind, name, body):
        parent, mangles_private_names = self.scope, self.mangles_private_names
        type_parameters = self.type_parameters
        self.type_parameters |= {item.name for item in getattr(node, "type_params", ())}
        self.scope = len(self.scopes)
        if kind == "class":
            self.mangles_private_names = bool(name.lstrip("_"))
        self.scopes.append(
            BindingScope(self.scope, parent, kind, name, self.span(node))
        )
        for item in body:
            self.visit(item)
        self.scope, self.mangles_private_names = parent, mangles_private_names
        self.type_parameters = type_parameters

    def _defaults(self, args):
        for expression in (*args.defaults, *args.kw_defaults):
            if expression is not None:
                self.visit(expression)

    def visit_arguments(self, node):
        for argument in (
            *node.posonlyargs,
            *node.args,
            node.vararg,
            *node.kwonlyargs,
            node.kwarg,
        ):
            if argument is not None:
                self._declare(argument.arg, "parameter", argument)

    def visit_FunctionDef(self, node):
        self._declare(node.name, "function", node)
        for decorator in node.decorator_list:
            self.visit(decorator)
        self._defaults(node.args)
        self._nested(
            node, "function", node.name, (*node.type_params, node.args, *node.body)
        )

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, node):
        self._defaults(node.args)
        self._nested(node, "lambda", "<lambda>", (node.args, node.body))

    def visit_ClassDef(self, node):
        self._declare(node.name, "class", node)
        for expression in node.decorator_list:
            self.visit(expression)
        type_parameters = self.type_parameters
        self.type_parameters |= {item.name for item in node.type_params}
        for expression in (*node.bases, *node.keywords):
            self.visit(expression)
        self.type_parameters = type_parameters
        self._nested(node, "class", node.name, (*node.type_params, *node.body))

    def visit_TypeAlias(self, node):
        self._declare(node.name.id, "type_alias", node.name)
        for parameter in node.type_params:
            self.visit(parameter)

    def visit_TypeVar(self, node):
        self._declare(node.name, "type_parameter", node)

    visit_TypeVarTuple = visit_ParamSpec = visit_TypeVar

    def _comprehension(self, node):
        first, *rest = node.generators
        self.visit(first.iter)
        values = (
            (node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,)
        )
        self._nested(
            node,
            "comprehension",
            "<comprehension>",
            (first.target, *first.ifs, *rest, *values),
        )

    visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = (
        _comprehension
    )

    def visit_NamedExpr(self, node):
        scope = self.scope
        while self.scopes[scope].kind == "comprehension":
            scope = self.scopes[scope].parent
        self._declare(node.target.id, "assignment", node.target, scope=scope)
        self.visit(node.value)

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Store):
            self._declare(node.id, "assignment", node)
        elif isinstance(node.ctx, ast.Del):
            self._declare(node.id, "deletion", node)
        elif isinstance(node.ctx, ast.Load):
            self._read(node)

    def visit_AugAssign(self, node):
        if isinstance(node.target, ast.Name):
            self._read(node.target)
        self.visit(node.target)
        self.visit(node.value)

    def visit_AnnAssign(self, node):
        if isinstance(node.target, ast.Name):
            self._declare(node.target.id, "annotation", node.target)
        else:
            self.visit(node.target)
        if node.value is not None:
            self.visit(node.value)

    def visit_Import(self, node):
        for alias in node.names:
            self._declare(alias.asname or alias.name.partition(".")[0], "import", alias)

    def visit_ImportFrom(self, node):
        for alias in node.names:
            kind = "wildcard_import" if alias.name == "*" else "import"
            self._declare(alias.asname or alias.name, kind, alias)

    def visit_Global(self, node):
        for name in node.names:
            self._declare(name, "global", node)

    def visit_Nonlocal(self, node):
        for name in node.names:
            self._declare(name, "nonlocal", node)

    def visit_ExceptHandler(self, node):
        if node.name is not None:
            self._declare(node.name, "exception", node)
        self.generic_visit(node)

    def visit_MatchAs(self, node):
        if node.name is not None:
            self._declare(node.name, "capture", node)
        self.generic_visit(node)

    visit_MatchStar = visit_MatchAs

    def visit_MatchMapping(self, node):
        if node.rest is not None:
            self._declare(node.rest, "capture", node)
        self.generic_visit(node)

    def index(self):
        directives = {
            (site.scope, site.name): site.kind
            for site in self.sites
            if site.kind in {"global", "nonlocal"}
        }
        local = {
            (site.owner, site.name)
            for site in self.sites
            if site.owner is not None and (site.owner, site.name) not in directives
        }
        groups = defaultdict(list)
        declarations = []
        for site in sorted(
            self.sites, key=lambda item: (item.span.start, item.span.end)
        ):
            owner = self._owner(site, directives, local)
            declaration = replace(site, owner=owner)
            declarations.append(declaration)
            if owner is not None and site.kind not in {"global", "nonlocal"}:
                groups[owner, site.name].append(declaration)
        bindings = tuple(
            Binding(name, scope, tuple(sites))
            for (scope, name), sites in sorted(groups.items())
        )
        references = tuple(
            replace(read, owner=self._reference_owner(read, directives, local))
            for read in sorted(self.reads, key=lambda item: item.span.start)
        )
        return BindingIndex(
            tuple(self.scopes), tuple(declarations), bindings, references
        )

    def _reference_owner(self, read, directives, local):
        scope = read.owner
        if scope is None:
            return None
        name = read.name
        if (scope, name) in directives:
            return self._owner(read, directives, local)
        if self.scopes[scope].kind == "class":
            return None
        if (scope, name) in local:
            return scope
        while (scope := self.scopes[scope].parent) is not None:
            match self.scopes[scope].kind:
                case "class":
                    if name == "__class__":
                        return None
                case "module":
                    return 0
                case _:
                    if directives.get((scope, name)) == "global":
                        return 0
                    if (scope, name) in local:
                        return scope
        return 0

    def _owner(self, site, directives, local):
        scope = site.owner
        if scope is None:
            return None
        directive = directives.get((scope, site.name))
        if directive == "global":
            return 0
        if directive == "nonlocal":
            while (scope := self.scopes[scope].parent) is not None:
                if (
                    self.scopes[scope].kind in {"function", "lambda"}
                    and (scope, site.name) in local
                ):
                    return scope
                if (
                    directives.get((scope, site.name)) == "global"
                    and self.scopes[scope].kind != "class"
                ):
                    break
            return None
        return scope
