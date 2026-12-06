"""Read Python source and report syntax and static imports."""

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from parse_py3 import Diagnostic, ImportSite, Position, Span, parse_file

from .discovery import select_sources, source_paths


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


def _compile_span(source: str, error: SyntaxError) -> Span:
    lines = re.split(r"(?<=\n)|(?<=\r)(?!\n)", source)

    def position(line: int, offset: int) -> Position:
        preceding = sum(len(item.encode("utf-8")) for item in lines[: line - 1])
        length = len(lines[line - 1].encode("utf-8")) if line <= len(lines) else 0
        column = min(max(0, offset - 1), length)
        return Position(line, column, preceding + column)

    line = error.lineno or 1
    offset = error.offset or 1
    start = position(line, offset)
    end = position(error.end_lineno or line, error.end_offset or offset)
    return Span(start, max(start, end))


def _analyse(path: Path, feature_version: int | None):
    parsed = parse_file(path, feature_version=feature_version)
    if parsed.tree is None:
        if feature_version is None:
            return parsed
        diagnostics = tuple(
            replace(
                item,
                code="PY003",
                message=f"Python 3.{feature_version} grammar: {item.message}",
            )
            if item.code == "PY001"
            else item
            for item in parsed.diagnostics
        )
        return replace(parsed, diagnostics=diagnostics)
    try:
        compile(parsed.tree, str(path), "exec", dont_inherit=True)
    except SyntaxError as error:
        message = (
            error.msg if feature_version is None else f"Host compiler: {error.msg}"
        )
        diagnostic = Diagnostic("PY001", message, _compile_span(parsed.source, error))
        return replace(parsed, imports=(), diagnostics=(diagnostic,))
    return parsed


def check(
    paths: Iterable[str | Path] | str | Path | None = None,
    *,
    feature_version: int | None = None,
    source_roots: Iterable[str | Path] | None = None,
    exclude: Iterable[str] | None = None,
    config: str | Path | None = None,
) -> ProjectReport:
    """Check syntax and collect statically visible Python import sites."""
    selection = select_sources(
        paths,
        source_roots=source_roots,
        exclude=exclude,
        feature_version=feature_version,
        config=config,
    )
    files = []
    for path in sorted(source_paths(selection)):
        parsed = _analyse(path, selection.feature_version)
        files.append(FileReport(path.as_posix(), parsed.diagnostics, parsed.imports))
    return ProjectReport(tuple(files))
