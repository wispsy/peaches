"""Resolve project configuration and discover Python sources."""

import os
import re
import subprocess
import sys
import tomllib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

_IGNORED = {"__pycache__", "build", "dist", "node_modules", "venv"}
_SUFFIXES = {".py", ".pyi"}
PYPROJECT_NAME = "pyproject.toml"


@dataclass(frozen=True)
class SourceSelection:
    paths: tuple[Path, ...]
    roots: tuple[Path, ...]
    exclude: tuple[str, ...]
    feature_version: int | None
    config_path: Path
    settings: dict
    project: object = None


def read_settings(
    config: str | Path | None, *, isolated: bool = False, nearest: bool = False,
) -> tuple[Path, dict, object]:
    if isolated:
        if config is not None:
            raise ValueError("An explicit config cannot be used in isolation")
        return Path(PYPROJECT_NAME), {}, None
    document = {}
    config_path = Path(PYPROJECT_NAME) if config is None else Path(config)
    if config is None and nearest and not config_path.exists():
        config_path = next(
            (parent / PYPROJECT_NAME for parent in Path.cwd().parents
             if (parent / PYPROJECT_NAME).exists()),
            config_path,
        )
    if config is not None or config_path.exists():
        with config_path.open("rb") as stream:
            document = tomllib.load(stream)
    tool = document.get("tool", {})
    if not isinstance(tool, dict):
        raise ValueError("Expected a [tool] table")
    settings = tool.get("peaches", {})
    if not isinstance(settings, dict):
        raise ValueError("Expected a [tool.peaches] table")
    return config_path, settings, document.get("project")


def select_sources(
    paths: Iterable[str | Path] | str | Path | None,
    *,
    source_roots: Iterable[str | Path] | None = None,
    exclude: Iterable[str] | None = None,
    feature_version: int | None = None,
    config: str | Path | None = None,
    isolated: bool = False,
    nearest: bool = False,
) -> SourceSelection:
    config_path, settings, project = read_settings(config, isolated=isolated, nearest=nearest)
    if source_roots is None:
        configured_roots = configured_strings(
            settings.get("source-roots", ["."]), "source-roots"
        )
        source_roots = (
            config_path.parent / directory for directory in configured_roots
        )
    root_paths = tuple(Path(root) for root in source_roots)
    roots = tuple(dict.fromkeys(root.resolve() for root in root_paths))
    for root in roots:
        if not root.is_dir():
            raise ValueError(f"Source root is not a directory: {root}")

    if paths is None:
        paths = root_paths
    elif isinstance(paths, (str, Path)):
        paths = (paths,)
    if exclude is None:
        exclude = configured_strings(settings.get("exclude", []), "exclude")
    if isinstance(exclude, str):
        raise TypeError("Expected exclude to be a sequence of glob patterns")
    patterns = tuple(exclude)
    if any(not isinstance(pattern, str) or not pattern for pattern in patterns):
        raise ValueError("Expected exclude to contain nonempty glob patterns")
    for key in ("force-exclude", "respect-gitignore"):
        if type(settings.get(key, False)) is not bool:
            raise ValueError(f"Expected {key} to be a boolean")
    if feature_version is None and "target-version" in settings:
        feature_version = target_minor(settings["target-version"])
    validate_target(feature_version)

    selected = tuple(Path(path) for path in paths)
    if not selected:
        raise ValueError("Expected at least one source path")
    return SourceSelection(
        selected, roots, patterns, feature_version, config_path, settings, project
    )


def configured_strings(value: object, name: str) -> list[str]:
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item for item in value
    ):
        raise ValueError(f"Expected {name} to be an array of nonempty strings")
    return value


def target_minor(value: object) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"3\.[0-9]{1,2}", value):
        raise ValueError("Expected a target version such as 3.12")
    return int(value[2:])


def validate_target(feature_version: int | None) -> None:
    if feature_version is not None and (
        type(feature_version) is not int or not 7 <= feature_version <= sys.version_info.minor
    ):
        raise ValueError(
            f"Expected a Python target between 3.7 and {sys.version_info.major}.{sys.version_info.minor}"
        )


def _raise_walk_error(error: OSError) -> None:
    raise error


def _excluded(relative: Path, patterns: tuple[str, ...]) -> bool:
    return any(fnmatchcase(relative.as_posix(), pattern) for pattern in patterns)


def _force_excluded(path: Path, selection: SourceSelection) -> bool:
    absolute = path.resolve()
    for root in selection.roots:
        if not absolute.is_relative_to(root):
            continue
        relative = absolute.relative_to(root)
        if any(
            part.parts and _excluded(part, selection.exclude)
            for part in (relative, *relative.parents)
        ):
            return True
    return False


def _git_root(config_path: Path) -> Path | None:
    directory = config_path.parent.resolve()
    return next(
        (parent for parent in (directory, *directory.parents) if (parent / ".git").exists()),
        None,
    )


def _git_visible(root: Path, candidates: Iterable[Path]) -> Iterator[Path]:
    # Use Git's rules for negations, nested ignore files and tracked paths
    # matching a pattern. NUL delimiters preserve spaces and newlines in names.
    paths = []
    for path in candidates:
        absolute = Path(os.path.abspath(path))
        key = b"./" + os.fsencode(absolute.relative_to(root).as_posix()) if absolute.is_relative_to(root) else None
        paths.append((path, key))
    relative = [key for _, key in paths if key is not None]
    ignored = set()
    if relative:
        result = subprocess.run(
            ["git", "check-ignore", "--no-index", "-z", "--stdin"],
            cwd=root, input=b"\0".join(relative) + b"\0", capture_output=True,
            check=False,
        )
        if result.returncode not in (0, 1):
            raise ValueError(f"Git could not check source exclusions in {root}")
        ignored.update(result.stdout.split(b"\0"))
    for path, key in paths:
        if key not in ignored:
            yield path


def source_paths(
    selection: SourceSelection, *, include_pyproject: bool = False,
) -> Iterator[Path]:
    seen = set()
    force = selection.settings.get("force-exclude", False)
    git_root = (
        _git_root(selection.config_path) if selection.settings.get("respect-gitignore") else None
    )
    for root in selection.paths:
        if root.is_file():
            if not _supported_input(root, include_pyproject):
                raise ValueError(f"Expected a Python source file: {root}")
            candidates = (root,)
        elif root.is_dir():
            if force and _force_excluded(root, selection):
                continue
            candidates = _walk(root, selection.exclude, include_pyproject)
        else:
            raise FileNotFoundError(f"Source path not found: {root}")
        if git_root is not None and root.is_dir():
            candidates = _git_visible(git_root, candidates)
        for path in candidates:
            if force and _force_excluded(path, selection):
                continue
            key = path.resolve()
            if key not in seen:
                seen.add(key)
                yield path


def _supported_input(path: Path, include_pyproject: bool) -> bool:
    return path.suffix in _SUFFIXES or (include_pyproject and path.name == PYPROJECT_NAME)


def _walk(root: Path, patterns: tuple[str, ...], include_pyproject: bool) -> Iterator[Path]:
    for directory, subdirectories, files in root.walk(on_error=_raise_walk_error):
        subdirectories[:] = sorted(
            name
            for name in subdirectories
            if not name.startswith(".")
            and name not in _IGNORED
            and not _excluded((directory / name).relative_to(root), patterns)
        )
        for name in sorted(files):
            path = directory / name
            if (
                _supported_input(path, include_pyproject)
                and not path.is_symlink()
                and not _excluded(path.relative_to(root), patterns)
                and path.is_file()
            ):
                yield path
