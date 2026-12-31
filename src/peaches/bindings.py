"""Immutable declaration sites and lexical name lookups for a Python file."""

import ast
import re
from collections import defaultdict
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import cached_property

from parse_py3 import Position, Span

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
    imported_name: str | None = None
    explicit_export: bool = False
    simple_assignment: bool = False
    conditional: bool = False
    decorated: bool = False
    binding_after: Position | None = None
    loop_target: bool = False
    guard_path: tuple[int, ...] = ()
    import_alias: bool = False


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
    annotation_names: frozenset[str] = frozenset()
    exported_names: frozenset[str] = frozenset()
    annotation_references: tuple[Reference, ...] = ()

    @cached_property
    def read_names(self) -> frozenset[tuple[int, str]]:
        return frozenset(
            (item.owner, item.name)
            for item in self.references
            if item.owner is not None
        )

    @cached_property
    def uncertain_names(self) -> frozenset[str]:
        return self.annotation_names | {
            item.name for item in self.references if item.owner is None
        }


class QualifiedNames:
    """Resolve unambiguous built-in and import spellings for lint rules."""

    def __init__(
        self, index: BindingIndex, span: Callable[[LocatedNode], Span], *,
        assume_static_namespace: bool = False, include_annotations: bool = False,
    ):
        self.span = span
        self.bindings = {(item.scope, item.name): item.declarations for item in index.bindings}
        references = (*index.references, *index.annotation_references) if include_annotations else index.references
        self.references = {item.span: item for item in references if item.owner is not None}
        self.ambiguous = (
            any(item.kind == "wildcard_import" for item in index.declarations)
            or (
                not assume_static_namespace
                and any(item.name in {"exec", "eval", "globals", "locals", "vars"} for item in index.references)
            )
        )

    def resolve(self, expression: ast.expr) -> str | None:
        if isinstance(expression, ast.Attribute):
            receiver = self.resolve(expression.value)
            return f"{receiver}.{expression.attr}" if receiver is not None else None
        if self.ambiguous or not isinstance(expression, ast.Name):
            return None
        read = self.references.get(self.span(expression))
        if read is None:
            return None
        declarations = self.bindings.get((read.owner, read.name), ())
        if not declarations and read.owner == 0:
            return f"builtins.{read.name}"
        if len(declarations) == 1:
            site = declarations[0]
            if site.imported_name and not site.conditional and site.span.end < read.span.start:
                source = site.imported_name
                if not source.startswith("."):
                    if ":" in source:
                        return source.replace(":", ".")
                    return source if site.import_alias else source.partition(".")[0]
        return None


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
        self.annotation_reads: list[Reference] = []
        self.annotation_names: set[str] = set()
        self.exported_names: set[str] = set()
        self.in_control_flow = False
        self.guard_path: tuple[int, ...] = ()
        self.next_guard = 0

    def _mangles(self, name):
        return (
            self.mangles_private_names
            and name.startswith("__")
            and not name.endswith("__")
        )

    def _declare(self, name, kind, node, *, scope=None, **facts):
        owner = self.scope if scope is None else scope
        if kind in {"wildcard_import", "type_parameter"} or self._mangles(name):
            owner = None
        self.sites.append(
            Declaration(
                name,
                kind,
                self.span(node),
                self.scope,
                owner,
                conditional=self.in_control_flow,
                guard_path=self.guard_path,
                **facts,
            )
        )

    def _annotation(self, expression, *, lookup_scope=None, type_parameters=()):
        if expression is None:
            return
        nodes = tuple(ast.walk(expression))
        scoped_expressions = (ast.Lambda, ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.DictComp, ast.NamedExpr)
        resolve = lookup_scope is not None and not any(isinstance(item, scoped_expressions) for item in nodes)
        for item in nodes:
            if isinstance(item, ast.Name):
                self.annotation_names.add(item.id)
                if resolve and item.id not in self.type_parameters and item.id not in type_parameters and not self._mangles(item.id):
                    self.annotation_reads.append(Reference(item.id, self.span(item), lookup_scope, lookup_scope))
            elif isinstance(item, ast.Constant) and isinstance(item.value, str):
                self.annotation_names.update(re.findall(r"[^\W\d]\w*", item.value))

    @contextmanager
    def _control_flow(self):
        enclosing = self.in_control_flow
        self.in_control_flow = True
        try:
            yield
        finally:
            self.in_control_flow = enclosing

    def _region(self, nodes, guard=None):
        if guard is None:
            guard = self.next_guard
            self.next_guard += 1
        enclosing = self.guard_path
        self.guard_path += (guard,)
        try:
            for node in nodes:
                self.visit(node)
        finally:
            self.guard_path = enclosing
        return guard

    def visit_If(self, node):
        with self._control_flow():
            self.visit(node.test)
            self._region(node.body)
            self._region(node.orelse)

    def visit_While(self, node):
        with self._control_flow():
            self.visit(node.test)
            self._region((*node.body, *node.orelse))

    def visit_For(self, node):
        with self._control_flow():
            self._loop_target(node.target)
            self.visit(node.iter)
            self._region((*node.body, *node.orelse))

    visit_AsyncFor = visit_For

    def visit_Try(self, node):
        with self._control_flow():
            guarded = self._region(node.body)
            for handler in node.handlers:
                self._region((handler,))
            self._region(node.orelse, guarded)
            self._region(node.finalbody)

    visit_TryStar = visit_Try

    def visit_With(self, node):
        with self._control_flow():
            for item in node.items:
                self.visit(item)
            self._region(node.body)

    visit_AsyncWith = visit_With

    def visit_Match(self, node):
        with self._control_flow():
            self.visit(node.subject)
            for case in node.cases:
                self._region((case,))

    def _loop_target(self, target):
        if isinstance(target, (ast.Tuple, ast.List)):
            for element in target.elts:
                self._loop_target(element)
        elif isinstance(target, ast.Starred):
            self._loop_target(target.value)
        elif isinstance(target, ast.Name):
            self._declare(target.id, "assignment", target, loop_target=True)
        else:
            self.visit(target)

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
                self._annotation(argument.annotation, lookup_scope=self.scopes[self.scope].parent)

    def visit_FunctionDef(self, node):
        self._declare(
            node.name,
            "function",
            node,
            decorated=bool(node.decorator_list),
            binding_after=self.span(node.body[0]).start,
        )
        for decorator in node.decorator_list:
            self.visit(decorator)
        self._defaults(node.args)
        self._annotation(node.returns, lookup_scope=self.scope, type_parameters={item.name for item in node.type_params})
        self._nested(
            node, "function", node.name, (*node.type_params, node.args, *node.body)
        )

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, node):
        self._defaults(node.args)
        self._nested(node, "lambda", "<lambda>", (node.args, node.body))

    def visit_ClassDef(self, node):
        self._declare(
            node.name,
            "class",
            node,
            decorated=bool(node.decorator_list),
            binding_after=self.span(node).end,
        )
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
        self._annotation(node.value)

    def visit_TypeVar(self, node):
        self._declare(node.name, "type_parameter", node)
        self._annotation(getattr(node, "bound", None))
        self._annotation(getattr(node, "default_value", None))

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
            self._collect_exports(node.target, node.value)
        self.visit(node.target)
        self.visit(node.value)

    def _collect_exports(self, target, value):
        if (
            self.scope == 0
            and target.id == "__all__"
            and isinstance(value, (ast.List, ast.Tuple))
        ):
            self.exported_names.update(
                item.value
                for item in value.elts
                if isinstance(item, ast.Constant) and isinstance(item.value, str)
            )

    def visit_Assign(self, node):
        for target in node.targets:
            if isinstance(target, ast.Name):
                self._declare(
                    target.id,
                    "assignment",
                    target,
                    simple_assignment=True,
                    binding_after=self.span(node.value).end,
                )
                self._collect_exports(target, node.value)
            else:
                self.visit(target)
        self.visit(node.value)

    def visit_AnnAssign(self, node):
        if isinstance(node.target, ast.Name):
            self._declare(
                node.target.id,
                "annotation",
                node.target,
                simple_assignment=node.value is not None,
            )
            self._collect_exports(node.target, node.value)
        else:
            self.visit(node.target)
        self._annotation(node.annotation, lookup_scope=self.scope)
        if node.value is not None:
            self.visit(node.value)

    def visit_Import(self, node):
        for alias in node.names:
            self._declare(
                alias.asname or alias.name.partition(".")[0],
                "import",
                alias,
                imported_name=alias.name,
                import_alias=alias.asname is not None,
                explicit_export=alias.asname == alias.name,
            )

    def visit_ImportFrom(self, node):
        for alias in node.names:
            if alias.name == "*":
                kind = "wildcard_import"
            elif not node.level and node.module == "__future__":
                kind = "future_import"
            else:
                kind = "import"
            prefix = "." * node.level + (node.module or "")
            self._declare(
                alias.asname or alias.name,
                kind,
                alias,
                imported_name=f"{prefix}:{alias.name}",
                explicit_export=alias.asname == alias.name,
            )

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
        annotation_references = tuple(
            replace(read, owner=self._reference_owner(read, directives, local))
            for read in sorted(self.annotation_reads, key=lambda item: item.span.start)
        )
        return BindingIndex(
            tuple(self.scopes),
            tuple(declarations),
            bindings,
            references,
            frozenset(self.annotation_names),
            frozenset(self.exported_names),
            annotation_references,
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
