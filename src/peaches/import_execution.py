"""Describe where imports can run using syntax and resolved lexical names."""

import ast
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from parse_py3 import Span

from .bindings import BindingIndex, LocatedNode

ImportScope = Literal["module", "class", "function"]
_GUARDS = (
    ast.If, ast.Match, ast.Try, ast.TryStar, ast.For, ast.AsyncFor,
    ast.While, ast.With, ast.AsyncWith,
)
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_TYPING = {"typing", "typing_extensions"}
_TYPE_CHECKING_IMPORTS = {f"{module}:TYPE_CHECKING" for module in _TYPING}
_IMPORT_ERRORS = {"ImportError", "ModuleNotFoundError"}


@dataclass(frozen=True)
class ImportExecution:
    """A possible import and the source context in which it appears."""

    span: Span
    kind: Literal["import", "wildcard", "future", "dynamic"]
    requested: str | None
    scopes: tuple[ImportScope, ...]
    conditional: bool
    type_checking_guard: bool
    import_error_handler: bool
    in_exception_handler: bool
    explicit_export: bool


def index_import_execution(
    tree: ast.Module, span: Callable[[LocatedNode], Span], index: BindingIndex,
) -> tuple[ImportExecution, ...]:
    bindings = {(binding.scope, binding.name): binding.declarations for binding in index.bindings}
    owners = {reference.span.start: reference.owner for reference in index.references}
    facts = []
    ancestry = []

    def imported_name(node):
        if not isinstance(node, ast.Name):
            return None
        position = span(node).start
        declarations = bindings.get((owners.get(position), node.id), ())
        if len(declarations) == 1:
            (site,) = declarations
            if site.kind == "import" and not site.conditional and site.span.start < position:
                return site.imported_name
        return None

    def is_typing_flag(node):
        if isinstance(node, ast.Attribute) and node.attr == "TYPE_CHECKING":
            return imported_name(node.value) in _TYPING
        return imported_name(node) in _TYPE_CHECKING_IMPORTS

    def is_dynamic_import(node):
        if isinstance(node, ast.Name):
            position = span(node).start
            return imported_name(node) == "importlib:import_module" or (
                node.id == "__import__" and owners.get(position) == 0
                and (0, "__import__") not in bindings
            )
        return (
            isinstance(node, ast.Attribute) and node.attr == "import_module"
            and imported_name(node.value) == "importlib"
        )

    def record(node, kind, requested, explicit_export=False):
        scopes: list[ImportScope] = ["module"]
        conditional = type_checking = optional = handler = False
        for parent, child in ancestry:
            if isinstance(parent, ast.ClassDef) and child in parent.body:
                scopes.append("class")
            elif (
                isinstance(parent, _FUNCTIONS)
                and (child is parent.body if isinstance(parent, ast.Lambda) else child in parent.body)
            ):
                scopes.append("function")
                optional = handler = False
            conditional |= isinstance(parent, _GUARDS)
            if isinstance(parent, ast.If):
                target = parent.test
                branch = parent.body
                if isinstance(target, ast.UnaryOp) and isinstance(target.op, ast.Not):
                    target = target.operand
                    branch = parent.orelse
                type_checking |= child in branch and is_typing_flag(target)
            if isinstance(parent, (ast.Try, ast.TryStar)) and child in parent.body:
                for clause in parent.handlers:
                    types = clause.type.elts if isinstance(clause.type, ast.Tuple) else (clause.type,)
                    optional |= any(
                        isinstance(exception, ast.Name) and exception.id in _IMPORT_ERRORS
                        for exception in types
                    )
            handler |= isinstance(parent, ast.ExceptHandler) and child in parent.body
        facts.append(
            ImportExecution(
                span(node), kind, requested, tuple(scopes), conditional, type_checking,
                optional, handler, explicit_export and scopes == ["module"],
            )
        )

    def visit(node):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            prefix = ""
            if isinstance(node, ast.ImportFrom):
                prefix = "." * node.level + (node.module or "")
                if node.module:
                    prefix += "."
            for alias in node.names:
                kind = "import"
                if alias.name == "*":
                    kind = "wildcard"
                elif isinstance(node, ast.ImportFrom) and not node.level and node.module == "__future__":
                    kind = "future"
                bound = alias.asname or alias.name.partition(".")[0]
                exported = alias.asname == alias.name or bound in index.exported_names
                record(node, kind, prefix + alias.name, exported and kind == "import")
        elif isinstance(node, ast.Call) and is_dynamic_import(node.func):
            record(node, "dynamic", None)
        for child in ast.iter_child_nodes(node):
            ancestry.append((node, child))
            visit(child)
            ancestry.pop()

    visit(tree)
    return tuple(facts)
