"""Evidence about a project's declared minimum Python version."""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from typing import TYPE_CHECKING

from parse_py3 import Position, Span

from .analysis import SourceContext
from .assessment import (
    Alternative,
    Assessment,
    Assumption,
    Certainty,
    Claim,
    Evidence,
    Observation,
)
from .discovery import SourceSelection

if TYPE_CHECKING:
    from evok.pep440 import BitPackedVersion

PYTHON_ADVISORY_CODES = frozenset({"PCH202", "PCH203", "PCH204", "PCH205"})

_MODULES = {"zoneinfo": 9, "graphlib": 9, "tomllib": 11, "annotationlib": 14}
_MEMBERS = {
    "asyncio": {"TaskGroup": 11, "timeout": 11, "timeout_at": 11, "QueueShutDown": 13},
    "builtins": {"aiter": 10, "anext": 10, "BaseExceptionGroup": 11, "ExceptionGroup": 11},
    "datetime": {"UTC": 11},
    "enum": {"StrEnum": 11},
    "functools": {"cache": 9, "Placeholder": 14},
    "itertools": {"pairwise": 10, "batched": 12},
    "typing": {
        "ParamSpec": 10,
        "TypeAlias": 10,
        "Never": 11,
        "NotRequired": 11,
        "Required": 11,
        "Self": 11,
        "TypeVarTuple": 11,
        "assert_never": 11,
        "dataclass_transform": 11,
        "override": 12,
        "TypeAliasType": 12,
        "NoDefault": 13,
        "ReadOnly": 13,
        "TypeIs": 13,
        "TypeForm": 15,
    },
}
_GENERIC_ALIASES = {
    "Dict": "dict", "FrozenSet": "frozenset", "List": "list", "Set": "set",
    "Tuple": "tuple", "Type": "type",
}


def _declared_floor(declaration: str) -> BitPackedVersion | None:
    from evok.pep440 import BitPackedVersion, SpecifierSet

    try:
        specifiers = SpecifierSet(declaration)
    except ValueError:
        return None
    candidates = []
    for specifier in specifiers.clauses:
        match = re.fullmatch(r"3\.(\d+)(?:\.(\d+))?(\.\*)?", specifier.target_str)
        if not match or specifier.op not in {">=", ">", "~=", "=="}:
            continue
        minor, patch, wildcard = match.groups()
        if wildcard and specifier.op != "==":
            continue
        patch_number = int(patch or 0) + (specifier.op == ">")
        candidates.append(BitPackedVersion(f"3.{minor}.{patch_number}"))
    if not candidates:
        return None
    floor = max(candidates)
    return floor if specifiers.contains(floor) else None


@dataclass(frozen=True)
class PythonVersionAdvice:
    config: Path
    roots: tuple[Path, ...]
    floor: BitPackedVersion
    declaration: str
    dependencies: tuple[str, ...]
    target: int | None

    @classmethod
    def from_selection(cls, selection: SourceSelection) -> "PythonVersionAdvice | None":
        project = selection.project
        if not isinstance(project, dict):
            return None
        declaration = project.get("requires-python")
        if not isinstance(declaration, str) or (floor := _declared_floor(declaration)) is None:
            return None
        dependencies = project.get("dependencies", [])
        return cls(
            selection.config_path,
            selection.roots,
            floor,
            declaration,
            tuple(item for item in dependencies if isinstance(item, str))
            if isinstance(dependencies, list) else (),
            selection.feature_version,
        )

    @property
    def _floor_evidence(self) -> Evidence:
        return Evidence("floor", f"[project].requires-python is {self.declaration!r}.")

    @cached_property
    def _project_root(self) -> Path:
        return self.config.resolve().parent

    def applies_to(self, path: str) -> bool:
        return Path(path).resolve().is_relative_to(self._project_root)

    def for_source(self, file: SourceContext) -> Iterator[Assessment]:
        tree = file._session_tree
        if tree is None or not self.applies_to(file.path):
            return
        floor = self.floor.release[1]
        if 7 <= floor < sys.version_info.minor and (self.target is None or self.target > floor):
            try:
                ast.parse(file.source, filename=file.path, feature_version=floor)
            except SyntaxError as error:
                span = _syntax_span(file, error)
                yield Assessment(
                    "PCH202",
                    Observation(f"Python 3.{floor} grammar rejected this source.", span),
                    evidence=(
                        self._floor_evidence,
                        Evidence("parser", error.msg, span),
                    ),
                    alternatives=(
                        Alternative("rewrite", "Use syntax supported by the declared floor."),
                        Alternative("raise-floor", "Raise the declared floor and requalify supported environments."),
                    ),
                )
        for module, member, span in _import_uses(file, tree):
            introduced = _MODULES.get(module) or _MEMBERS.get(module, {}).get(member)
            replacement = _modern_target(module, member, floor)
            newer = introduced is not None and introduced > floor
            if not (newer or replacement) or self._has_local_module(module):
                continue
            name = f"{module}.{member}" if member else module
            if newer:
                yield Assessment(
                    "PCH203",
                    Observation(f"The standard-library {name} first appears in Python 3.{introduced}.", span),
                    evidence=(
                        self._floor_evidence,
                        Evidence("import", f"This source refers to {name} through a module-level import.", span),
                    ),
                    assumptions=(Assumption("stdlib", "The import resolves to the standard library."),),
                    consequences=(Claim(
                        "The import or symbol lookup can fail on the minimum supported interpreter.",
                        Certainty.INFERRED, ("floor", "import"), ("stdlib",),
                    ),),
                    alternatives=(
                        Alternative("fallback", "Use an older API or provide a tested compatibility fallback."),
                        Alternative("raise-floor", "Raise the declared floor and requalify supported environments."),
                    ),
                )
            if replacement:
                yield Assessment(
                    "PCH204",
                    Observation(f"The declared floor supports {replacement} in place of {name}.", span),
                    evidence=(self._floor_evidence, Evidence("import", f"This source refers to {name}.", span)),
                    assumptions=(Assumption(
                        "semantics",
                        "All uses can migrate without changing runtime behavior, public annotations, or exception handling.",
                    ),),
                    alternatives=(Alternative(
                        "modernize", f"Review substituting {replacement}.", preconditions=("semantics",),
                    ),),
                )

    def _has_local_module(self, module: str) -> bool:
        return any(
            (root / f"{module}.py").is_file()
            or (root / f"{module}.pyi").is_file()
            or (root / module).is_dir()
            for root in (self._project_root, *self.roots)
        )

    def for_project(self) -> Iterator[Assessment]:
        from evok.pep440 import SpecifierSet
        from evok.requirements import Requirement

        start = Position(1, 0, 0)
        span = Span(start, start)
        for declaration in self.dependencies:
            try:
                requirement = Requirement.parse(declaration)
                if requirement.marker is not None or requirement.url is not None:
                    continue
                installed = distribution(requirement.name)
                version = installed.version
                if not version or not requirement.specifier.contains(version, prereleases=True):
                    continue
                required = installed.metadata.get("Requires-Python")
                if not required or SpecifierSet(required).contains(self.floor):
                    continue
            except (ValueError, PackageNotFoundError):
                continue
            candidate = f"{requirement.name} {version}"
            yield Assessment(
                "PCH205",
                Observation(f"Installed {candidate} excludes Python {self.floor}.", span),
                evidence=(
                    self._floor_evidence,
                    Evidence("dependency", f"The direct requirement is {declaration!r}."),
                    Evidence("metadata", f"Installed {candidate} declares Requires-Python: {required}."),
                ),
                alternatives=(
                    Alternative("resolve-at-floor", "Resolve and test the dependency on the declared minimum."),
                    Alternative("raise-floor", "Raise the declared floor if a compatible release cannot be used."),
                ),
            )


def _syntax_span(file: SourceContext, error: SyntaxError) -> Span:
    def position(line: int, offset: int) -> Position:
        text = file.lines[line - 1]
        return file.position(line, len(text[:max(0, offset - 1)].encode("utf-8")))

    line = error.lineno or 1
    offset = error.offset or 1
    start = position(line, offset)
    end = position(error.end_lineno or line, error.end_offset or offset)
    return Span(start, max(start, end))


def _import_uses(
    file: SourceContext, tree: ast.Module
) -> Iterator[tuple[str, str | None, Span]]:
    modules = {}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for name in node.names:
                span = file.span(name)
                yield name.name, None, span
                if name.name in _MEMBERS or name.name == "typing_extensions":
                    modules[name.asname or name.name] = (name.name, span)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for name in node.names:
                yield node.module, name.name, file.span(name)
    if not modules:
        return

    index = file.bindings
    assert index is not None
    unambiguous = modules.keys() & {
        binding.name for binding in index.bindings
        if binding.scope == 0 and len(binding.declarations) == 1
    }
    reads = {
        reference.span: modules[reference.name]
        for reference in index.references
        if reference.owner == 0 and reference.name in unambiguous
    }
    for node in _unguarded_nodes(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            span = file.span(node.value)
            if bound := reads.get(span):
                module, imported = bound
                if imported.end <= span.start:
                    yield module, node.attr, file.span(node)


def _unguarded_nodes(node: ast.AST) -> Iterator[ast.AST]:
    if isinstance(node, (
        ast.AsyncFor, ast.BoolOp, ast.For, ast.If, ast.IfExp, ast.Match, ast.Try,
        ast.TryStar, ast.While,
    )):
        return
    yield node
    for child in ast.iter_child_nodes(node):
        yield from _unguarded_nodes(child)


def _modern_target(module: str, member: str | None, floor: int) -> str | None:
    if module == "typing":
        if floor >= 10 and member in {"Optional", "Union"}:
            return "the | union operator"
        if floor >= 9 and member is not None:
            return _GENERIC_ALIASES.get(member)
    if module == "tomli" and floor >= 11 and member in {None, "load", "loads", "TOMLDecodeError"}:
        return f"tomllib.{member}" if member else "tomllib"
    if module == "typing_extensions" and member is not None:
        introduced = _MEMBERS["typing"].get(member)
        if introduced is not None and floor >= introduced:
            return f"typing.{member}"
    return None
