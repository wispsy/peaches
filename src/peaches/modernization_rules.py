"""Opt-in version-aware and stub-specific diagnostics."""

import ast
import sys
from collections.abc import Iterator

from .bindings import QualifiedNames
from .rules import Finding, Rule, RuleContext

_TYPE_PARAMETER_FACTORIES = {
    f"{module}.{name}"
    for module in ("typing", "typing_extensions")
    for name in ("TypeVar", "ParamSpec", "TypeVarTuple")
}


def _utc_alias(context: RuleContext) -> Iterator[Finding]:
    if (context.feature_version or sys.version_info.minor) < 11:
        return
    names = QualifiedNames(context.bindings, context.span)
    for node in ast.walk(context.tree):
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load) and names.resolve(node) == "datetime.timezone.utc":
            yield Finding(context.span(node), "Use datetime.UTC for the UTC timezone singleton")


def _typing_text(context: RuleContext) -> Iterator[Finding]:
    names = QualifiedNames(context.bindings, context.span, include_annotations=True)
    for node in ast.walk(context.tree):
        if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load):
            qualified = names.resolve(node)
            if qualified in {"typing.Text", "typing_extensions.Text"}:
                yield Finding(context.span(node), f"{qualified} is a deprecated alias for str")


def _private_stub_parameter(context: RuleContext) -> Iterator[Finding]:
    if not context.path.endswith(".pyi"):
        return
    names = QualifiedNames(context.bindings, context.span)
    for node in context.tree.body:
        match node:
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.Call(func=factory)) if not name.startswith("_"):
                if names.resolve(factory) in _TYPE_PARAMETER_FACTORIES:
                    yield Finding(context.span(factory), f"Stub type parameter {name!r} should start with an underscore")


UP017 = Rule("UP017", _utc_alias, category="style", requires={"tree", "bindings"})
UP019 = Rule("UP019", _typing_text, category="style", requires={"tree", "bindings"})
PYI001 = Rule("PYI001", _private_stub_parameter, category="style", requires={"tree", "bindings"})
