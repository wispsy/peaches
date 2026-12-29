"""Static validation of standardized pyproject.toml metadata."""

from collections.abc import Iterator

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


def metadata_issues(document: dict) -> Iterator[str]:
    if "project" in document:
        project = document["project"]
        if isinstance(project, dict):
            yield from _project_issues(project)
        else:
            yield "project: expected a table"
