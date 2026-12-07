"""Opt-in correctness rules using the shared lexical binding index."""

import builtins

from .bindings import Binding, BindingIndex
from .rules import Finding, Rule, RuleContext

_MODULE_NAMES = frozenset(vars(builtins)) | {
    "__annotations__",
    "__builtins__",
    "__cached__",
    "__file__",
    "__loader__",
    "__name__",
    "__package__",
    "__path__",
    "__spec__",
}
_DYNAMIC_NAMES = {"eval", "exec", "globals", "locals", "vars"}


def _unused(index: BindingIndex, binding: Binding) -> bool:
    return (
        (binding.scope, binding.name) not in index.read_names
        and binding.name not in index.uncertain_names
        and not (binding.scope == 0 and binding.name in index.exported_names)
    )


def _unused_imports(context: RuleContext):
    index = context.bindings
    if any(ref.name in _DYNAMIC_NAMES for ref in index.references):
        return
    for binding in index.bindings:
        sites = binding.declarations
        if not _unused(index, binding) or any(
            site.kind != "import" or site.explicit_export or site.conditional
            for site in sites
        ):
            continue
        imports = {site.imported_name for site in sites}
        if len(imports) == 1:
            yield Finding(sites[-1].span, f"Imported name {binding.name!r} is unused")


def _redefined_imports(context: RuleContext):
    index = context.bindings
    if any(ref.name in _DYNAMIC_NAMES for ref in index.references):
        return
    for binding in index.bindings:
        sites = binding.declarations
        if len(sites) < 2 or not _unused(index, binding):
            continue
        first = sites[0]
        if first.kind == "import" and all(
            site.kind == "import"
            and site.imported_name == first.imported_name
            and not (site.explicit_export or site.conditional)
            for site in sites
        ):
            for site in sites[1:]:
                yield Finding(
                    site.span, f"Redefinition of unused import {binding.name!r}"
                )


def _undefined_names(context: RuleContext):
    index = context.bindings
    if any(site.kind == "wildcard_import" for site in index.declarations) or any(
        ref.name in {"eval", "exec", "globals"} for ref in index.references
    ):
        return
    declared = _MODULE_NAMES | {
        binding.name for binding in index.bindings if binding.scope == 0
    }
    for read in index.references:
        if read.owner == 0 and read.name not in declared:
            yield Finding(read.span, f"Undefined name {read.name!r}")


def _unused_locals(context: RuleContext):
    index = context.bindings
    dynamic_scopes = {
        ref.scope for ref in index.references if ref.name in _DYNAMIC_NAMES
    }
    for binding in index.bindings:
        if (
            index.scopes[binding.scope].kind != "function"
            or binding.scope in dynamic_scopes
            or binding.name.startswith("_")
            or len(binding.declarations) != 1
            or not _unused(index, binding)
        ):
            continue
        site = binding.declarations[0]
        if site.simple_assignment and not site.conditional:
            yield Finding(
                site.span, f"Local variable {binding.name!r} is assigned but never used"
            )


RUFF_CORE_RULES = (
    Rule("F401", _unused_imports, requires={"bindings"}),
    Rule("F811", _redefined_imports, requires={"bindings"}),
    Rule("F821", _undefined_names, requires={"bindings"}),
    Rule("F841", _unused_locals, requires={"bindings"}),
)
