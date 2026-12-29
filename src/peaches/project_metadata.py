"""Static validation of standardized pyproject.toml metadata."""

from collections.abc import Iterator
from graphlib import CycleError, TopologicalSorter
from pathlib import PureWindowsPath

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import InvalidName, canonicalize_name
from packaging.version import InvalidVersion, Version

# PEP 808 permits a backend to append to these static lists and tables.
_EXTENDABLE_FIELDS = frozenset({
    "authors", "classifiers", "dependencies", "entry-points", "gui-scripts",
    "import-names", "import-namespaces", "keywords", "license-files", "maintainers",
    "optional-dependencies", "scripts", "urls",
})
_DYNAMIC_FIELDS = _EXTENDABLE_FIELDS | {
    "description", "license", "readme", "requires-python", "version",
}
_PROJECT_FIELDS = _DYNAMIC_FIELDS | {"name", "dynamic"}
_UNSET = object()


def _string_array(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _project_issues(project: dict) -> Iterator[str]:
    for key in sorted(project.keys() - _PROJECT_FIELDS):
        yield f"project.{key}: unknown metadata field"

    name = project.get("name")
    try:
        if not isinstance(name, str):
            raise InvalidName
        canonicalize_name(name, validate=True)
    except InvalidName:
        yield "project.name: expected a valid distribution name"

    dynamic_value = project.get("dynamic", [])
    dynamic = set()
    if not _string_array(dynamic_value):
        yield "project.dynamic: expected an array of field names"
    else:
        dynamic = set(dynamic_value)
        for key in sorted(dynamic - _DYNAMIC_FIELDS):
            yield f"project.dynamic: {key!r} is not a dynamic metadata field"
        for key in sorted(dynamic & project.keys() & (_DYNAMIC_FIELDS - _EXTENDABLE_FIELDS)):
            yield f"project.{key}: cannot be both static and dynamic"

    version = project.get("version", _UNSET)
    if version is _UNSET:
        if "version" not in dynamic:
            yield "project.version: specify a version or list it in project.dynamic"
    else:
        try:
            if not isinstance(version, str):
                raise InvalidVersion
            Version(version)
        except InvalidVersion:
            yield "project.version: expected a PEP 440 version string"

    requires_python = project.get("requires-python", _UNSET)
    if requires_python is not _UNSET:
        try:
            if not isinstance(requires_python, str):
                raise InvalidSpecifier
            SpecifierSet(requires_python)
        except InvalidSpecifier:
            yield "project.requires-python: expected a Python version specifier string"

    if "description" in project and (
        not isinstance(project["description"], str) or "\n" in project["description"] or "\r" in project["description"]
    ):
        yield "project.description: expected a single-line string"
    for key in ("keywords", "classifiers"):
        if key in project and not _string_array(project[key]):
            yield f"project.{key}: expected an array of strings"


def _requirement_issue(value: str, field: str) -> Iterator[str]:
    try:
        Requirement(value)
    except InvalidRequirement:
        yield f"{field}: invalid requirement {value!r}"


def _requirements(values: object, field: str) -> Iterator[str]:
    if not _string_array(values):
        yield f"{field}: expected an array of requirement strings"
        return
    for value in values:
        yield from _requirement_issue(value, field)


def _normalized_names(table: dict, field: str) -> Iterator[tuple[str, str | None, str | None]]:
    spellings = {}
    for name in table:
        try:
            normalized = canonicalize_name(name, validate=True)
        except InvalidName:
            yield name, None, f"{field}: invalid name {name!r}"
            continue
        if normalized in spellings:
            other = spellings[normalized]
            yield name, None, f"{field}: {name!r} and {other!r} normalize to the same name"
            continue
        spellings[normalized] = name
        yield name, normalized, None


def _project_dependencies(project: dict) -> Iterator[str]:
    if "dependencies" in project:
        yield from _requirements(project["dependencies"], "project.dependencies")
    field = "project.optional-dependencies"
    extras = project.get("optional-dependencies", {})
    if not isinstance(extras, dict):
        yield f"{field}: expected a table"
        return
    for extra, _, problem in _normalized_names(extras, field):
        if problem:
            yield problem
        yield from _requirements(extras[extra], f"{field}.{extra}")


def _dotted_identifier(text: str) -> bool:
    return all(part.isidentifier() for part in text.split("."))


def _object_reference(text: object, *, needs_attribute: bool = False) -> bool:
    if not isinstance(text, str):
        return False
    module, separator, attribute = text.partition(":")
    return _dotted_identifier(module) and (
        _dotted_identifier(attribute) if separator else not needs_attribute
    )


def _local_path(path: str) -> bool:
    if not path or "\x00" in path:
        return False
    portable = PureWindowsPath(path)
    if portable.anchor:
        return False
    depth = 0
    for part in portable.parts:
        depth += -1 if part == ".." else 1
        if depth < 0:
            return False
    return True


def _build_issues(build: dict) -> Iterator[str]:
    if "requires" not in build:
        yield "build-system.requires: required when the build-system table is present"
    else:
        yield from _requirements(build["requires"], "build-system.requires")
    if "build-backend" in build and not _object_reference(build["build-backend"]):
        yield "build-system.build-backend: expected a module or module:object reference"
    if "backend-path" in build:
        paths = build["backend-path"]
        if not _string_array(paths) or not all(_local_path(path) for path in paths):
            yield "build-system.backend-path: expected paths within the project"


def _dependency_group_issues(groups: dict) -> Iterator[str]:
    field = "dependency-groups"
    names = {}
    for name, normalized, problem in _normalized_names(groups, field):
        if problem:
            yield problem
        else:
            names[normalized] = name
    graph = {}
    for normalized, name in names.items():
        items = groups[name]
        includes = []
        graph[normalized] = includes
        if not isinstance(items, list):
            yield f"{field}.{name}: expected an array"
            continue
        for item in items:
            if isinstance(item, str):
                yield from _requirement_issue(item, f"{field}.{name}")
            elif isinstance(item, dict) and item.keys() == {"include-group"} and isinstance(item["include-group"], str):
                target = canonicalize_name(item["include-group"])
                if target not in names:
                    yield f"{field}.{name}: unknown included group {item['include-group']!r}"
                else:
                    includes.append(target)
            else:
                yield f"{field}.{name}: expected a requirement or include-group table"
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as error:
        cycle = " -> ".join(names[item] for item in error.args[1])
        yield f"{field}: cyclic includes ({cycle})"


def metadata_issues(document: dict) -> Iterator[str]:
    if "project" in document:
        project = document["project"]
        if isinstance(project, dict):
            yield from _project_issues(project)
            yield from _project_dependencies(project)
        else:
            yield "project: expected a table"
    if "build-system" in document:
        build = document["build-system"]
        if isinstance(build, dict):
            yield from _build_issues(build)
        else:
            yield "build-system: expected a table"
    if "dependency-groups" in document:
        groups = document["dependency-groups"]
        if isinstance(groups, dict):
            yield from _dependency_group_issues(groups)
        else:
            yield "dependency-groups: expected a table"
