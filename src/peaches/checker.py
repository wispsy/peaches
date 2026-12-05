"""Read Python source and report syntax and static imports."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from parse_py3 import Diagnostic, ImportSite, parse_file


@dataclass(frozen=True)
class FileReport:
    path: str
    diagnostics: tuple[Diagnostic, ...]
    imports: tuple[ImportSite, ...]


@dataclass(frozen=True)
class ProjectReport:
    files: tuple[FileReport, ...]

    @property
    def passed(self) -> bool:
        return all(not report.diagnostics for report in self.files)


_IGNORED = {"__pycache__", "build", "dist", "node_modules", "venv"}
_SUFFIXES = {".py", ".pyi"}


def _source_paths(roots: Iterable[str | Path]) -> Iterator[Path]:
    seen = set()
    for supplied in roots:
        root = Path(supplied)
        if root.is_file():
            if root.suffix not in _SUFFIXES:
                raise ValueError(f"Expected a Python source file: {root}")
            candidates = (root,)
        elif root.is_dir():
            found = []
            for directory, subdirectories, files in root.walk():
                subdirectories[:] = sorted(
                    name
                    for name in subdirectories
                    if not name.startswith(".") and name not in _IGNORED
                )
                found.extend(
                    directory / name
                    for name in sorted(files)
                    if Path(name).suffix in _SUFFIXES
                    and not (directory / name).is_symlink()
                )
            candidates = tuple(found)
        else:
            raise FileNotFoundError(f"Source path not found: {root}")
        for path in candidates:
            key = path.resolve()
            if key not in seen:
                seen.add(key)
                yield path


def check(
    paths: Iterable[str | Path] | str | Path = ".",
    *,
    feature_version: int | None = None,
) -> ProjectReport:
    """Check syntax and collect statically visible Python import sites."""
    if isinstance(paths, (str, Path)):
        paths = (paths,)
    files = []
    for path in sorted(_source_paths(paths)):
        parsed = parse_file(path, feature_version=feature_version, check_compile=True)
        files.append(FileReport(path.as_posix(), parsed.diagnostics, parsed.imports))
    return ProjectReport(tuple(files))
