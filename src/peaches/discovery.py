"""Resolve project configuration and discover Python sources."""

import re
import sys
import tomllib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

_IGNORED = {"__pycache__", "build", "dist", "node_modules", "venv"}
_SUFFIXES = {".py", ".pyi"}


@dataclass(frozen=True)
class SourceSelection:
    paths: tuple[Path, ...]
    roots: tuple[Path, ...]
    exclude: tuple[str, ...]
    feature_version: int | None
    config_path: Path
    settings: dict
    project: object = None


def read_settings(config: str | Path | None) -> tuple[Path, dict, object]:
    document = {}
    config_path = Path("pyproject.toml") if config is None else Path(config)
    if config is not None or config_path.exists():
        with config_path.open("rb") as stream:
            document = tomllib.load(stream)
    settings = document.get("tool", {}).get("peaches", {})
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
) -> SourceSelection:
    config_path, settings, project = read_settings(config)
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
    if type(settings.get("force-exclude", False)) is not bool:
        raise ValueError("Expected force-exclude to be a boolean")
    if feature_version is None and "target-version" in settings:
        feature_version = target_minor(settings["target-version"])
    if feature_version is not None and (
        type(feature_version) is not int
        or not 7 <= feature_version <= sys.version_info.minor
    ):
        raise ValueError(
            f"Expected a Python target between 3.7 and {sys.version_info.major}.{sys.version_info.minor}"
        )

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


def source_paths(selection: SourceSelection) -> Iterator[Path]:
    seen = set()
    force = selection.settings.get("force-exclude", False)
    for root in selection.paths:
        if root.is_file():
            if root.suffix not in _SUFFIXES:
                raise ValueError(f"Expected a Python source file: {root}")
            candidates = (root,)
        elif root.is_dir():
            if force and _force_excluded(root, selection):
                continue
            candidates = _walk(root, selection.exclude)
        else:
            raise FileNotFoundError(f"Source path not found: {root}")
        for path in candidates:
            if force and _force_excluded(path, selection):
                continue
            key = path.resolve()
            if key not in seen:
                seen.add(key)
                yield path


def _walk(root: Path, patterns: tuple[str, ...]) -> Iterator[Path]:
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
                path.suffix in _SUFFIXES
                and not path.is_symlink()
                and not _excluded(path.relative_to(root), patterns)
                and path.is_file()
            ):
                yield path
