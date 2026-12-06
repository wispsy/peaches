"""Build a static import graph from configured Python source roots."""

import ast
import sys
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from importlib.util import resolve_name
from pathlib import Path
from typing import Literal

from parse_py3 import ImportSite, Span

from .analysis import SourceContext, analyse_files
from .checker import ProjectReport, file_report
from .discovery import SourceSelection, select_sources

Resolution = Literal["local", "external", "unresolved", "ambiguous"]
_GUARDS = (
    ast.If,
    ast.Match,
    ast.Try,
    ast.TryStar,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.With,
    ast.AsyncWith,
)


@dataclass(frozen=True, order=True)
class Module:
    name: str
    path: str
    is_package: bool = False
    is_namespace: bool = False


@dataclass(frozen=True)
class ImportEdge:
    source: Module
    requested: str
    resolution: Resolution
    candidates: tuple[Module, ...]
    span: Span
    conditional: bool


@dataclass(frozen=True)
class ImportGraph:
    modules: tuple[Module, ...]
    edges: tuple[ImportEdge, ...]
    report: ProjectReport


def _module(file: SourceContext, roots: tuple[Path, ...]) -> tuple[Module, Path]:
    path = Path(file.path).resolve()
    matches = [root for root in roots if path.is_relative_to(root)]
    if not matches:
        raise ValueError(f"Source is outside the configured roots: {file.path}")
    root = max(matches, key=lambda directory: len(directory.parts))
    relative = path.relative_to(root)
    is_package = path.stem == "__init__" and relative.parent != Path(".")
    parts = (
        relative.parts[:-1]
        if is_package
        else (
            *relative.parts[:-1],
            path.stem,
        )
    )
    if any(not part.isidentifier() for part in parts):
        raise ValueError(f"Source path cannot form a Python module name: {file.path}")
    return Module(".".join(parts), file.path, is_package), root


def _module_index(
    entries: Iterable[tuple[Module, Path]],
) -> dict[str, tuple[Module, ...]]:
    concrete = defaultdict(set)
    namespaces = defaultdict(set)
    for module, root in entries:
        concrete[module.name].add(module)
        parts = module.name.split(".")
        for length in range(1, len(parts)):
            name = ".".join(parts[:length])
            directory = root.joinpath(*parts[:length]).as_posix()
            namespaces[name].add(
                Module(name, directory, is_package=True, is_namespace=True)
            )
    index = {}
    for name in sorted(
        concrete.keys() | namespaces.keys(), key=lambda name: (name.count("."), name)
    ):
        candidates = concrete.get(name, set())
        portions = namespaces.get(name, set())
        parent, _, _ = name.rpartition(".")
        if parent:
            package_paths = {
                _package_directory(item)
                for item in index.get(parent, ())
                if item.is_package
            }
            candidates = {
                item for item in candidates if _import_directory(item) in package_paths
            }
            portions = {
                item for item in portions if _import_directory(item) in package_paths
            }
        runtime = {
            Path(item.path).with_suffix("")
            for item in candidates
            if Path(item.path).suffix == ".py"
        }
        available = candidates or portions
        if available:
            index[name] = tuple(
                sorted(
                    item
                    for item in available
                    if Path(item.path).suffix != ".pyi"
                    or Path(item.path).with_suffix("") not in runtime
                )
            )
    return index


def _package_directory(module: Module) -> Path:
    path = Path(module.path).resolve()
    return path if module.is_namespace else path.parent


def _import_directory(module: Module) -> Path:
    if module.is_package:
        return _package_directory(module).parent
    return Path(module.path).resolve().parent


def _conditional_imports(tree: ast.Module | None) -> set[tuple[int, int]]:
    positions = set()

    def visit(node: ast.AST, conditional: bool) -> None:
        if conditional and isinstance(node, (ast.Import, ast.ImportFrom)):
            positions.add((node.lineno, node.col_offset))
        guarded = conditional or isinstance(node, _GUARDS)
        for child in ast.iter_child_nodes(node):
            visit(child, guarded)

    if tree is not None:
        visit(tree, False)
    return positions


def _requests(
    site: ImportSite, module: Module, index: dict[str, tuple[Module, ...]]
) -> Iterator[tuple[str, str | None]]:
    if site.kind == "import":
        for alias in site.names:
            yield alias.name, alias.name
        return
    prefix = "." * site.level + (site.module or "")
    package = module.name if module.is_package else module.name.rpartition(".")[0]
    try:
        base = resolve_name(prefix, package)
    except ImportError:
        base = None
    for alias in site.names:
        requested = f"{prefix}{'' if prefix.endswith('.') else '.'}{alias.name}"
        submodule = f"{base}.{alias.name}"
        if (
            base
            and any(item.is_package for item in index.get(base, ()))
            and submodule in index
        ):
            yield requested, submodule
        else:
            yield requested, base


def _resolve(
    target: str | None,
    index: dict[str, tuple[Module, ...]],
    external: set[str],
    *,
    relative: bool,
) -> tuple[Resolution, tuple[Module, ...]]:
    candidates = index.get(target, ())
    if len(candidates) == 1 or (
        candidates and all(item.is_namespace for item in candidates)
    ):
        return "local", candidates
    if candidates:
        return "ambiguous", candidates
    if target and not relative:
        root = target.split(".", 1)[0]
        if root in external and root not in index:
            return "external", ()
    return "unresolved", ()


def graph_from_sources(
    selection: SourceSelection,
    sources: tuple[SourceContext, ...],
    external_modules: Iterable[str],
) -> ImportGraph:
    entries = [(file, *_module(file, selection.roots)) for file in sources]
    index = _module_index((module, root) for _, module, root in entries)
    externals = set(sys.stdlib_module_names).union(external_modules)
    edges = []
    for file, module, _ in entries:
        guards = _conditional_imports(file.tree)
        for site in file.imports:
            position = site.span.start
            for requested, target in _requests(site, module, index):
                resolution, candidates = _resolve(
                    target, index, externals, relative=bool(site.level)
                )
                edges.append(
                    ImportEdge(
                        module,
                        requested,
                        resolution,
                        candidates,
                        site.span,
                        (position.line, position.byte_column) in guards,
                    )
                )
    modules = {module for _, module, _ in entries}
    modules.update(
        item
        for candidates in index.values()
        for item in candidates
        if item.is_namespace
    )
    return ImportGraph(
        tuple(sorted(modules)),
        tuple(edges),
        ProjectReport(tuple(file_report(file) for file in sources)),
    )


def build_import_graph(
    paths: Iterable[str | Path] | str | Path | None = None,
    *,
    external_modules: Iterable[str] = (),
    source_roots: Iterable[str | Path] | None = None,
    exclude: Iterable[str] | None = None,
    feature_version: int | None = None,
    config: str | Path | None = None,
) -> ImportGraph:
    """Resolve statically visible imports without importing target modules."""
    selection = select_sources(
        paths,
        source_roots=source_roots,
        exclude=exclude,
        feature_version=feature_version,
        config=config,
    )
    return graph_from_sources(
        selection, tuple(analyse_files(selection)), external_modules
    )
