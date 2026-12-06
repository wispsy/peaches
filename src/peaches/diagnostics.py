"""Shared diagnostic and source edit records."""

from dataclasses import dataclass
from typing import Literal

from parse_py3 import Diagnostic as ParserDiagnostic
from parse_py3 import Span

Severity = Literal["error", "warning", "info"]
Category = Literal["syntax", "compatibility", "correctness", "style", "architecture"]
Safety = Literal["safe", "unsafe"]


@dataclass(frozen=True)
class RelatedLocation:
    path: str
    span: Span
    message: str


@dataclass(frozen=True)
class SourceEdit:
    """One half-open replacement in the diagnostic's source file."""

    span: Span
    replacement: str
    expected: str
    safety: Safety


@dataclass(frozen=True)
class Diagnostic(ParserDiagnostic):
    severity: Severity = "error"
    category: Category = "syntax"
    explanation: str | None = None
    evidence: tuple[str, ...] = ()
    related: tuple[RelatedLocation, ...] = ()
    edits: tuple[SourceEdit, ...] = ()
