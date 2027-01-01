"""Programmable Python source verification."""

from .advice import (
    BUILTIN_ADVISORIES,
    AdvicePreview,
    AdviceReport,
    Advisory,
    AdvisoryContext,
    AdvisoryError,
    FileAdvice,
    advise,
)
from .analysis import Analysis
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
from .bindings import Binding, BindingIndex, BindingScope, Declaration, Reference
from .builtins import BUILTIN_RULES
from .checker import FileReport, ProjectReport, check
from .diagnostics import Diagnostic, RelatedLocation, SourceEdit
from .edits import EditError, EditPlan, plan_edits, preview_fixes
from .flow import BindingAvailability
from .graph import ImportEdge, ImportGraph, Module, build_import_graph
from .import_execution import ImportExecution
from .policy import (
    ArchitecturePolicy,
    Boundary,
    check_architecture,
    evaluate_architecture,
)
from .rules import Finding, Rule, RuleContext, RuleError, lint, rule_inventory
from .verification import VerificationReport, VerificationStage, verify

__all__ = [
    "BUILTIN_ADVISORIES",
    "BUILTIN_RULES",
    "AdvicePreview",
    "AdviceReport",
    "Advisory",
    "AdvisoryContext",
    "AdvisoryError",
    "Alternative",
    "Analysis",
    "ArchitecturePolicy",
    "Assessment",
    "Assumption",
    "Binding",
    "BindingAvailability",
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
    "ImportExecution",
    "ImportGraph",
    "Module",
    "Observation",
    "ProjectReport",
    "Recommendation",
    "Reference",
    "RelatedLocation",
    "Rule",
    "RuleContext",
    "RuleError",
    "SourceEdit",
    "VerificationReport",
    "VerificationStage",
    "advise",
    "build_import_graph",
    "check",
    "check_architecture",
    "evaluate_architecture",
    "lint",
    "plan_edits",
    "preview_fixes",
    "rule_inventory",
    "verify",
]
