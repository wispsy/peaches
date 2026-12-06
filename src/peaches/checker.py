"""Read Python source and report syntax and static imports."""

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from parse_py3 import ImportSite, Position, Span, parse_file

from .diagnostics import Diagnostic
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
        return all(
            diagnostic.severity != "error"
            for report in self.files
            for diagnostic in report.diagnostics
        )

    def to_dict(self, *, schema: int = 2) -> dict:
        """Serialize this report with an explicit wire schema."""
        if schema not in (1, 2):
            raise ValueError(f"Unsupported report schema: {schema}")
        files = asdict(self)["files"]
        if schema == 1:
            for file in files:
                file["diagnostics"] = tuple(
                    {key: item[key] for key in ("code", "message", "span")}
                    for item in file["diagnostics"]
                )
        return {"schema": schema, "passed": self.passed, "files": files}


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
        diagnostics = []
        for item in parsed.diagnostics:
            if feature_version is not None and item.code == "PY001":
                diagnostic = Diagnostic(
                    "PY003",
                    f"Python 3.{feature_version} grammar: {item.message}",
                    item.span,
                    category="compatibility",
                    explanation="The host parser rejected this source in its approximate target grammar.",
                )
            else:
                diagnostic = Diagnostic(item.code, item.message, item.span)
            diagnostics.append(diagnostic)
        return replace(parsed, diagnostics=tuple(diagnostics))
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
