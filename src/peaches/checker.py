"""Read Python source and report syntax and static imports."""

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

from parse_py3 import ImportSite

from .analysis import AnalysisSession, SourceContext
from .diagnostics import Diagnostic
from .discovery import select_sources


@dataclass(frozen=True)
class FileReport:
    path: str
    diagnostics: tuple[Diagnostic, ...]
    imports: tuple[ImportSite, ...]
    suppressed: tuple[Diagnostic, ...] = ()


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
        for file in files:
            if schema == 1 or not file["suppressed"]:
                del file["suppressed"]
        if schema == 1:
            for file in files:
                file["diagnostics"] = tuple(
                    {key: item[key] for key in ("code", "message", "span")}
                    for item in file["diagnostics"]
                )
        return {"schema": schema, "passed": self.passed, "files": files}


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
    return ProjectReport(
        tuple(file_report(file) for file in AnalysisSession(selection).files())
    )


def file_report(
    file: SourceContext,
    findings: Iterable[Diagnostic] = (),
    *,
    suppressed: tuple[Diagnostic, ...] = (),
) -> FileReport:
    diagnostics = sorted(
        (*file.diagnostics, *findings),
        key=lambda item: (item.span.start, item.code, item.span.end, item.message),
    )
    return FileReport(file.path, tuple(diagnostics), file.imports, suppressed)
