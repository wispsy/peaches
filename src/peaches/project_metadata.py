"""Static validation of standardized pyproject.toml metadata."""

import re
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.message import Message
from graphlib import CycleError, TopologicalSorter
from pathlib import Path, PurePosixPath, PureWindowsPath

from packaging.licenses import InvalidLicenseExpression, canonicalize_license_expression
from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import InvalidName, canonicalize_name
from packaging.version import InvalidVersion, Version

from .toml_keys import KeyPath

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
_README_SUFFIXES = {".md", ".rst", ".txt"}
_README_CONTENT_TYPES = {"text/markdown", "text/plain", "text/x-rst"}
_ENTRY_GROUP = re.compile(r"\w+(?:\.\w+)*")
_LICENSE_GLOB = re.compile(r"(?:[\w .*/?-]|\[[\w .-]+\])+")
_GLOB_RANGE = re.compile(r"\[([\w .-]+)\]")



@dataclass(frozen=True)
class MetadataIssue:
    path: KeyPath
    detail: str

    @property
    def message(self) -> str:
        return f"{'.'.join(self.path)}: {self.detail}"


def _string_array(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _project_issues(project: dict) -> Iterator[MetadataIssue]:
    for key in sorted(project.keys() - _PROJECT_FIELDS):
        yield MetadataIssue(("project", key), "unknown metadata field")

    name = project.get("name")
    try:
        if not isinstance(name, str):
            raise InvalidName
        canonicalize_name(name, validate=True)
    except InvalidName:
        yield MetadataIssue(("project", "name"), "expected a valid distribution name")

    dynamic_value = project.get("dynamic", [])
    dynamic = set()
    if not _string_array(dynamic_value):
        yield MetadataIssue(("project", "dynamic"), "expected an array of field names")
    else:
        dynamic = set(dynamic_value)
        for key in sorted(dynamic - _DYNAMIC_FIELDS):
            yield MetadataIssue(("project", "dynamic"), f"{key!r} is not a dynamic metadata field")
        for key in sorted(dynamic & project.keys() & (_DYNAMIC_FIELDS - _EXTENDABLE_FIELDS)):
            yield MetadataIssue(("project", key), "cannot be both static and dynamic")

    version = project.get("version", _UNSET)
    if version is _UNSET:
        if "version" not in dynamic:
            yield MetadataIssue(("project", "version"), "specify a version or list it in project.dynamic")
    else:
        try:
            if not isinstance(version, str):
                raise InvalidVersion
            Version(version)
        except InvalidVersion:
            yield MetadataIssue(("project", "version"), "expected a PEP 440 version string")

    requires_python = project.get("requires-python", _UNSET)
    if requires_python is not _UNSET:
        try:
            if not isinstance(requires_python, str):
                raise InvalidSpecifier
            SpecifierSet(requires_python)
        except InvalidSpecifier:
            yield MetadataIssue(("project", "requires-python"), "expected a Python version specifier string")

    if "description" in project and (
        not isinstance(project["description"], str) or "\n" in project["description"] or "\r" in project["description"]
    ):
        yield MetadataIssue(("project", "description"), "expected a single-line string")
    for key in ("keywords", "classifiers"):
        if key in project and not _string_array(project[key]):
            yield MetadataIssue(("project", key), "expected an array of strings")


def _requirement_issue(value: str, field: KeyPath) -> Iterator[MetadataIssue]:
    try:
        Requirement(value)
    except InvalidRequirement:
        yield MetadataIssue(field, f"invalid requirement {value!r}")


def _requirements(values: object, field: KeyPath) -> Iterator[MetadataIssue]:
    if not _string_array(values):
        yield MetadataIssue(field, "expected an array of requirement strings")
        return
    for value in values:
        yield from _requirement_issue(value, field)


def _normalized_names(
    table: dict, field: KeyPath,
) -> Iterator[tuple[str, str | None, MetadataIssue | None]]:
    spellings = {}
    for name in table:
        try:
            normalized = canonicalize_name(name, validate=True)
        except InvalidName:
            yield name, None, MetadataIssue((*field, name), f"invalid name {name!r}")
            continue
        if normalized in spellings:
            other = spellings[normalized]
            yield name, None, MetadataIssue(
                (*field, name), f"{name!r} and {other!r} normalize to the same name",
            )
            continue
        spellings[normalized] = name
        yield name, normalized, None


def _project_dependencies(project: dict) -> Iterator[MetadataIssue]:
    if "dependencies" in project:
        yield from _requirements(project["dependencies"], ("project", "dependencies"))
    field = ("project", "optional-dependencies")
    extras = project.get("optional-dependencies", {})
    if not isinstance(extras, dict):
        yield MetadataIssue(field, "expected a table")
        return
    for extra, _, problem in _normalized_names(extras, field):
        if problem:
            yield problem
        yield from _requirements(extras[extra], (*field, extra))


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


def _resolve_reference(root: Path, path: Path) -> Path:
    resolved = path.resolve(strict=True)
    if not resolved.is_relative_to(root):
        raise ValueError("resolves outside the project")
    return resolved


def _file_problem(root: Path, path: Path, encoding: str = "utf-8") -> str | None:
    try:
        resolved = _resolve_reference(root, path)
        if not stat.S_ISREG(resolved.stat().st_mode):
            return "expected a regular file"
        with resolved.open(encoding=encoding) as source:
            while source.read(65536):
                pass
    except UnicodeError:
        return f"expected {encoding} text"
    except LookupError:
        return f"unsupported text encoding {encoding!r}"
    except FileNotFoundError:
        return "file does not exist"
    except OSError:
        return "could not read file"
    except RuntimeError:
        return "symbolic link loop"
    except ValueError as error:
        return str(error)
    return None


def _directory_problem(root: Path, path: Path) -> str | None:
    try:
        resolved = _resolve_reference(root, path)
        if not stat.S_ISDIR(resolved.stat().st_mode):
            return "expected a directory"
    except FileNotFoundError:
        return "directory does not exist"
    except OSError:
        return "could not access directory"
    except RuntimeError:
        return "symbolic link loop"
    except ValueError as error:
        return str(error)
    return None


def _build_issues(build: dict, root: Path) -> Iterator[MetadataIssue]:
    if "requires" not in build:
        yield MetadataIssue(("build-system", "requires"), "required when the build-system table is present")
    else:
        yield from _requirements(build["requires"], ("build-system", "requires"))
    if "build-backend" in build and not _object_reference(build["build-backend"]):
        yield MetadataIssue(("build-system", "build-backend"), "expected a module or module:object reference")
    if "backend-path" in build:
        paths = build["backend-path"]
        if not _string_array(paths) or not all(_local_path(path) for path in paths):
            yield MetadataIssue(("build-system", "backend-path"), "expected paths within the project")
        else:
            for path in paths:
                if problem := _directory_problem(root, root / path):
                    yield MetadataIssue(("build-system", "backend-path"), f"{path!r}: {problem}")


def _dependency_group_issues(groups: dict) -> Iterator[MetadataIssue]:
    field = ("dependency-groups",)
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
            yield MetadataIssue((*field, name), "expected an array")
            continue
        for item in items:
            if isinstance(item, str):
                yield from _requirement_issue(item, (*field, name))
            elif isinstance(item, dict) and item.keys() == {"include-group"} and isinstance(item["include-group"], str):
                target = canonicalize_name(item["include-group"])
                if target not in names:
                    yield MetadataIssue((*field, name), f"unknown included group {item['include-group']!r}")
                else:
                    includes.append(target)
            else:
                yield MetadataIssue((*field, name), "expected a requirement or include-group table")
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as error:
        cycle = " -> ".join(names[item] for item in error.args[1])
        yield MetadataIssue(field, f"cyclic includes ({cycle})")


def _valid_readme(readme: object) -> bool:
    if isinstance(readme, str):
        return _local_path(readme) and PurePosixPath(readme).suffix.lower() in _README_SUFFIXES
    if not isinstance(readme, dict):
        return False
    content_type = readme.get("content-type")
    if not isinstance(content_type, str) or content_type.partition(";")[0].strip().lower() not in _README_CONTENT_TYPES:
        return False
    return (
        readme.keys() == {"file", "content-type"}
        and isinstance(readme["file"], str) and _local_path(readme["file"])
        or readme.keys() == {"text", "content-type"} and isinstance(readme["text"], str)
    )


def _valid_contact(contact: object) -> bool:
    if not isinstance(contact, dict) or not contact or contact.keys() - {"name", "email"}:
        return False
    if not all(isinstance(value, str) and value.strip() and "\n" not in value and "\r" not in value for value in contact.values()):
        return False
    if "," in contact.get("name", ""):
        return False
    if "email" in contact:
        try:
            Address(addr_spec=contact["email"])
        except (ValueError, HeaderParseError):
            return False
    return True


def _entry_points(entries: object, field: KeyPath, *, scripts: bool = False) -> Iterator[MetadataIssue]:
    if not isinstance(entries, dict):
        yield MetadataIssue(field, "expected a table of entry points")
        return
    for name, reference in entries.items():
        if not name or name != name.strip() or name.startswith("[") or any(c in name for c in "=\r\n"):
            yield MetadataIssue((*field, name), f"invalid entry point name {name!r}")
        if not _object_reference(reference, needs_attribute=scripts):
            yield MetadataIssue((*field, name), "invalid entry point object reference")


def _project_entries(project: dict) -> Iterator[MetadataIssue]:
    for name in ("scripts", "gui-scripts"):
        if name in project:
            yield from _entry_points(project[name], ("project", name), scripts=True)
    groups = project.get("entry-points", {})
    if not isinstance(groups, dict):
        yield MetadataIssue(("project", "entry-points"), "expected a table of entry point groups")
        return
    for name, entries in groups.items():
        field = ("project", "entry-points", name)
        if name in {"console_scripts", "gui_scripts"}:
            yield MetadataIssue(field, "use a dedicated project script table")
        elif not _ENTRY_GROUP.fullmatch(name):
            yield MetadataIssue(field, "invalid entry point group")
        else:
            yield from _entry_points(entries, field)


def _valid_license(license_value: object) -> bool:
    if isinstance(license_value, str):
        try:
            canonicalize_license_expression(license_value)
        except InvalidLicenseExpression:
            return False
        return True
    return isinstance(license_value, dict) and (
        license_value.keys() == {"file"}
        and isinstance(license_value["file"], str) and _local_path(license_value["file"])
        or license_value.keys() == {"text"} and isinstance(license_value["text"], str)
    )


def _valid_license_glob(pattern: str) -> bool:
    if not _LICENSE_GLOB.fullmatch(pattern) or pattern.startswith("/") or ".." in pattern.split("/"):
        return False
    for match in _GLOB_RANGE.finditer(pattern):
        chars = match[1]
        index = 0
        while index + 2 < len(chars):
            if chars[index + 1] != "-":
                index += 1
            else:
                if chars[index] > chars[index + 2]:
                    return False
                index += 3
    return True


def _import_name_issues(project: dict) -> Iterator[MetadataIssue]:
    resolved = {}
    for key in ("import-names", "import-namespaces"):
        names = set()
        resolved[key] = names
        if key not in project:
            continue
        values = project[key]
        if not _string_array(values) or (not values and key == "import-namespaces"):
            detail = "expected an array of import names"
            if key == "import-namespaces":
                detail += " with at least one item"
            yield MetadataIssue(("project", key), detail)
            continue
        for value in values:
            name, separator, modifier = value.partition(";")
            name = name.strip()
            if not separator and value == "" and key == "import-names":
                continue
            if not _dotted_identifier(name) or (separator and modifier.strip() != "private"):
                yield MetadataIssue(("project", key), f"invalid import name {value!r}")
            else:
                names.add(name)
    for name in sorted(resolved["import-names"] & resolved["import-namespaces"]):
        yield MetadataIssue(("project", "import-names"), f"{name!r} also appears in project.import-namespaces")


def _license_matches(root: Path, pattern: str) -> Iterator[MetadataIssue]:
    field = ("project", "license-files")
    parts = pattern.split("/")
    if not PurePosixPath(pattern).parts:
        yield MetadataIssue(field, f"{pattern!r} does not match any files")
        return
    normalized = "/".join(part if part == "**" else re.sub(r"\*+", "*", part) for part in parts)
    if parts[-1] == "**":
        normalized += "/*"  # Python 3.12 interprets a terminal ** as directories only.
    found = False
    for path in sorted(root.glob(normalized, case_sensitive=True)):
        problem = _file_problem(root, path)
        if problem == "expected a regular file":
            continue
        found = True
        if problem:
            relative = path.relative_to(root).as_posix()
            yield MetadataIssue(field, f"{pattern!r} matched {relative!r}: {problem}")
    if not found:
        yield MetadataIssue(field, f"{pattern!r} does not match any files")


def _presentation_files(project: dict, root: Path) -> Iterator[MetadataIssue]:
    if "readme" in project:
        readme = project["readme"]
        field = ("project", "readme")
        if not _valid_readme(readme):
            yield MetadataIssue(field, "expected a supported README path or one file/text key and a content type")
        elif isinstance(readme, str):
            if problem := _file_problem(root, root / readme):
                yield MetadataIssue(field, f"{readme!r}: {problem}")
        elif "file" in readme:
            value = readme["file"]
            content = Message()
            content["Content-Type"] = readme["content-type"]
            encoding = content.get_content_charset() or "utf-8"
            if problem := _file_problem(root, root / value, encoding):
                yield MetadataIssue((*field, "file"), f"{value!r}: {problem}")
    if "license" in project:
        license_value = project["license"]
        field = ("project", "license")
        if not _valid_license(license_value):
            yield MetadataIssue(field, "expected an SPDX expression or a legacy file/text table")
        elif isinstance(license_value, dict) and "file" in license_value:
            value = license_value["file"]
            if problem := _file_problem(root, root / value):
                yield MetadataIssue((*field, "file"), f"{value!r}: {problem}")

    if "license-files" in project:
        patterns = project["license-files"]
        if not _string_array(patterns):
            yield MetadataIssue(("project", "license-files"), "expected an array of relative glob patterns")
        else:
            for pattern in dict.fromkeys(patterns):
                if _valid_license_glob(pattern):
                    yield from _license_matches(root, pattern)
                else:
                    yield MetadataIssue(("project", "license-files"), f"invalid relative glob {pattern!r}")


def _project_presentation(project: dict, root: Path) -> Iterator[MetadataIssue]:
    yield from _presentation_files(project, root)
    for key in ("authors", "maintainers"):
        if key not in project:
            continue
        entries = project[key]
        if not isinstance(entries, list):
            yield MetadataIssue(("project", key), "expected an array of contacts")
        else:
            for index, contact in enumerate(entries, 1):
                if not _valid_contact(contact):
                    yield MetadataIssue(("project", key), f"entry {index} must have a valid name or email")
    urls = project.get("urls", {})
    if not isinstance(urls, dict) or not all(label and len(label) <= 32 and isinstance(url, str) and url for label, url in urls.items()):
        yield MetadataIssue(("project", "urls"), "expected URLs with nonempty labels up to 32 characters")
    yield from _project_entries(project)
    yield from _import_name_issues(project)


def metadata_issues(document: dict, root: Path) -> Iterator[MetadataIssue]:
    if "project" in document:
        project = document["project"]
        if isinstance(project, dict):
            yield from _project_issues(project)
            yield from _project_dependencies(project)
            yield from _project_presentation(project, root)
        else:
            yield MetadataIssue(("project",), "expected a table")
    if "build-system" in document:
        build = document["build-system"]
        if isinstance(build, dict):
            yield from _build_issues(build, root)
        else:
            yield MetadataIssue(("build-system",), "expected a table")
    if "dependency-groups" in document:
        groups = document["dependency-groups"]
        if isinstance(groups, dict):
            yield from _dependency_group_issues(groups)
        else:
            yield MetadataIssue(("dependency-groups",), "expected a table")
    if "tool" in document:
        tool = document["tool"]
        if not isinstance(tool, dict):
            yield MetadataIssue(("tool",), "expected a table")
        else:
            for name, settings in tool.items():
                if not isinstance(settings, dict):
                    yield MetadataIssue(("tool", name), "expected a table")
