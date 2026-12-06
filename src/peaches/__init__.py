"""Programmable Python source verification."""

from .advice import AdviceReport, FileAdvice, advise
from .assessment import (
    Alternative,
    Assessment,
    Assumption,
    Certainty,
    Claim,
    Evidence,
    Observation,
    Recommendation,
)
from .bindings import Binding, BindingIndex, BindingScope, Declaration
from .builtins import BUILTIN_RULES
from .checker import FileReport, ProjectReport, check
from .diagnostics import Diagnostic, RelatedLocation, SourceEdit
from .edits import EditError, EditPlan, plan_edits, preview_fixes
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
    "AdviceReport",
    "Alternative",
    "ArchitecturePolicy",
    "Assessment",
    "Assumption",
    "Binding",
    "BindingIndex",
    "BindingScope",
    "Boundary",
    "Certainty",
    "Claim",
    "Declaration",
    "Diagnostic",
    "EditError",
    "EditPlan",
    "Evidence",
    "FileAdvice",
    "FileReport",
    "Finding",
    "ImportEdge",
    "ImportGraph",
    "Module",
    "Observation",
    "ProjectReport",
    "Recommendation",
    "RelatedLocation",
    "Rule",
    "RuleContext",
    "RuleError",
    "SourceEdit",
    "advise",
    "build_import_graph",
    "check",
    "check_architecture",
    "evaluate_architecture",
    "lint",
    "plan_edits",
    "preview_fixes",
]
