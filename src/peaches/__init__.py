"""Programmable Python source verification."""

from .builtins import BUILTIN_RULES
from .checker import FileReport, ProjectReport, check
from .diagnostics import Diagnostic, RelatedLocation, SourceEdit
from .graph import ImportEdge, ImportGraph, Module, build_import_graph
from .policy import (
    ArchitecturePolicy,
    Boundary,
    check_architecture,
    evaluate_architecture,
)
from .rules import Finding, Rule, RuleContext, RuleError, lint

__all__ = [
    "BUILTIN_RULES",
    "ArchitecturePolicy",
    "Boundary",
    "Diagnostic",
    "FileReport",
    "Finding",
    "ImportEdge",
    "ImportGraph",
    "Module",
    "ProjectReport",
    "RelatedLocation",
    "Rule",
    "RuleContext",
    "RuleError",
    "SourceEdit",
    "build_import_graph",
    "check",
    "check_architecture",
    "evaluate_architecture",
    "lint",
]
