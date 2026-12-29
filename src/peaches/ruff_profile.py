"""Opt-in correctness rules using the shared lexical binding index."""

import __future__
import ast
import builtins
from bisect import bisect_left
from collections import defaultdict
from itertools import pairwise

from parse_py3 import Span

from .bindings import Binding, BindingIndex
from .format_strings import BRACE_FORMAT_RULES, PERCENT_FORMAT_RULES
from .rules import Finding, Rule, RuleContext
from .statement_rules import STARRED_ASSIGNMENT_RULES, STATEMENT_SCOPE_RULES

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
_FUTURE_FEATURES = frozenset(__future__.all_feature_names)
_DEFINITIONS = {"function", "class"}
_REPLACED_BY_DEFINITION = _DEFINITIONS | {"assignment"}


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


def _import_shadowed_by_loop(context: RuleContext):
    index = context.bindings
    declarations = defaultdict(list)
    for site in index.declarations:
        if site.kind in {"global", "nonlocal", "type_parameter", "wildcard_import"}:
            continue
        if site.kind != "annotation" or site.simple_assignment:
            declarations[site.scope, site.name].append(site)

    surrounding_classes = {}
    for scope in index.scopes:
        surrounding_classes[scope.id] = (
            scope.id if scope.kind == "class" else surrounding_classes.get(scope.parent)
        )
    for target in index.declarations:
        if not target.loop_target:
            continue
        scope = index.scopes[target.scope]
        boundary = target.span.start
        directed = target.owner is not None and target.owner != target.scope
        private = target.owner is None
        while True:
            sites = declarations[scope.id, target.name]
            previous = bisect_left(sites, boundary, key=lambda site: site.span.start) - 1
            if previous >= 0:
                prior = sites[previous]
                visible = not prior.conditional or prior.guard_path == target.guard_path
                if prior.kind in {"import", "future_import"} and visible:
                    yield Finding(
                        target.span,
                        f"Import {target.name!r} from line {prior.span.start.line} shadowed by loop variable",
                    )
                break
            if scope.parent is None or directed:
                break
            child = scope
            scope = index.scopes[scope.parent]
            while scope.kind == "class" and scope.parent is not None:
                scope = index.scopes[scope.parent]
            if private and surrounding_classes[scope.id] != surrounding_classes[target.scope]:
                break
            boundary = scope.span.end if child.kind == "function" else child.span.start


def _redefined_unused(context: RuleContext):
    index = context.bindings
    if any(ref.name in _DYNAMIC_NAMES for ref in index.references):
        return
    reads = defaultdict(list)
    for ref in index.references:
        reads[ref.owner, ref.name].append(ref.span.start)
    names = None
    for binding in index.bindings:
        sites = binding.declarations
        if len(sites) < 2 or binding.name in index.uncertain_names:
            continue
        first = sites[0]
        if first.kind == "import" and _unused(index, binding) and all(
            site.kind == "import"
            and site.imported_name == first.imported_name
            and not (site.explicit_export or site.conditional)
            for site in sites
        ):
            for site in sites[1:]:
                yield Finding(
                    site.span, f"Redefinition of unused import {binding.name!r}"
                )
            continue
        positions = reads[binding.scope, binding.name]
        for previous, current in pairwise(sites):
            if (
                previous.scope != binding.scope
                or current.scope != binding.scope
                or previous.conditional
                or current.conditional
                or previous.decorated
                or not (
                    previous.kind in _DEFINITIONS and current.simple_assignment
                    or current.kind in _DEFINITIONS
                    and previous.kind in _REPLACED_BY_DEFINITION
                )
            ):
                continue
            first_read = bisect_left(positions, previous.span.start)
            bound_at = current.binding_after or current.span.start
            if first_read < len(positions) and positions[first_read] < bound_at:
                continue
            span = current.span
            if current.kind in _DEFINITIONS:
                if names is None:
                    names = tuple(token for token in context.tokens if token.kind == "NAME")
                header = bisect_left(names, span.start, key=lambda token: token.span.start)
                name_index = header + (2 if names[header].text == "async" else 1)
                span = names[name_index].span
            yield Finding(span, f"Redefinition of unused name {binding.name!r}")


def _undefined_names(context: RuleContext):
    index = context.bindings
    if any(site.kind == "wildcard_import" for site in index.declarations):
        return
    for read in _unknown_module_reads(index):
        yield Finding(read.span, f"Undefined name {read.name!r}")


def _unknown_module_reads(index: BindingIndex):
    if any(ref.name in {"eval", "exec", "globals"} for ref in index.references):
        return
    declared = _MODULE_NAMES | {
        binding.name for binding in index.bindings if binding.scope == 0
    }
    for read in index.references:
        if read.owner == 0 and read.name not in declared:
            yield read


def _is_future_import(node: ast.AST) -> bool:
    return isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "__future__"


def _late_future_import(context: RuleContext):
    tree = context.parsed_tree
    permitted = set()
    for statement in tree.body[1 if ast.get_docstring(tree) is not None else 0:]:
        if not _is_future_import(statement):
            break
        permitted.add(statement)
    for statement in ast.walk(tree):
        if _is_future_import(statement) and statement not in permitted:
            yield Finding(
                context.span(statement), "Future imports must occur at the beginning of the file",
            )


def _nested_wildcard_import(context: RuleContext):
    scopes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    pending = [(context.parsed_tree, False)]
    while pending:
        node, nested = pending.pop()
        if isinstance(node, ast.ImportFrom):
            if nested and node.names[0].name == "*":
                yield Finding(context.span(node), "Wildcard imports are only allowed at module scope")
        else:
            inside_scope = nested or isinstance(node, scopes)
            pending.extend((child, inside_scope) for child in ast.iter_child_nodes(node))


def _unknown_future_feature(context: RuleContext):
    for node in ast.walk(context.parsed_tree):
        if isinstance(node, ast.ImportFrom) and _is_future_import(node):
            for alias in node.names:
                if alias.name not in _FUTURE_FEATURES:
                    yield Finding(context.span(alias), f"Undefined future feature {alias.name!r}")


def _wildcard_imports(context: RuleContext):
    for site in context.imports:
        if any(alias.name == "*" for alias in site.names):
            yield Finding(site.span, "Wildcard import prevents static name resolution")


def _possibly_from_wildcard_import(context: RuleContext):
    index = context.bindings
    first = min(
        (site.span.end for site in index.declarations
         if site.kind == "wildcard_import" and site.scope == 0 and not site.conditional),
        default=None,
    )
    if first is not None:
        for read in _unknown_module_reads(index):
            if read.span.start >= first:
                yield Finding(read.span, f"{read.name!r} may come from a wildcard import")


def _print_redirection(context: RuleContext):
    index = context.bindings
    if (
        any(site.kind == "wildcard_import" for site in index.declarations)
        or any(read.name in _DYNAMIC_NAMES for read in index.references)
    ):
        return
    bindings = {(binding.scope, binding.name): binding.declarations for binding in index.bindings}
    references = {read.span: read for read in index.references if read.owner is not None}

    for node in ast.walk(context.tree):
        if not isinstance(node, ast.BinOp) or not isinstance(node.op, ast.RShift):
            continue
        left = node.left
        if isinstance(left, ast.Name):
            receiver, expected_import = left, "builtins:print"
        elif isinstance(left, ast.Attribute) and left.attr == "print" and isinstance(left.value, ast.Name):
            receiver, expected_import = left.value, "builtins"
        else:
            continue
        reference = references.get(context.span(receiver))
        if reference is None:
            continue
        declarations = bindings.get((reference.owner, reference.name), ())
        is_builtin = left is receiver and reference.name == "print" and reference.owner == 0 and not declarations
        is_import = (
            len(declarations) == 1 and declarations[0].kind == "import"
            and declarations[0].imported_name == expected_import and not declarations[0].conditional
            and declarations[0].span.end < reference.span.start
        )
        if is_builtin or is_import:
            yield Finding(context.span(left), "Use print(..., file=...) instead of redirecting print with >>")


def _undefined_exports(context: RuleContext):
    index = context.bindings
    names = {binding.name: binding.declarations for binding in index.bindings if binding.scope == 0}
    if (
        "__getattr__" in names
        or any(site.kind == "wildcard_import" for site in index.declarations)
        or any(read.name in _DYNAMIC_NAMES | {"__all__"} for read in index.references)
    ):
        return
    if len(names.get("__all__", ())) != 1:
        return
    for statement in context.tree.body:
        if (
            isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
            and statement.targets[0].id == "__all__"
            and isinstance(statement.value, (ast.List, ast.Tuple))
        ):
            for entry in statement.value.elts:
                if isinstance(entry, ast.Constant) and isinstance(entry.value, str) and entry.value not in names:
                    yield Finding(context.span(entry), f"Undefined export {entry.value!r}")


def _undefined_local(context: RuleContext):
    index = context.bindings
    module_bindings = {
        binding.name: binding.declarations[0].span.start
        for binding in index.bindings
        if binding.scope == 0 and not binding.declarations[0].conditional
    }
    first_local = {
        (binding.scope, binding.name): (
            binding.declarations[0].binding_after or binding.declarations[0].span.start
        )
        for binding in index.bindings if binding.scope != 0
    }
    reported = set()
    for fact in context.binding_availability:
        name = fact.reference.name
        key = fact.reference.scope, name
        earlier = module_bindings.get(name)
        if (
            fact.status == "unbound" and key not in reported
            and earlier is not None
            and earlier < fact.reference.span.start < first_local[key]
        ):
            reported.add(key)
            yield Finding(fact.reference.span, f"Local variable {name!r} read before binding")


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


def _unused_annotations(context: RuleContext):
    index = context.bindings
    for binding in index.bindings:
        if (
            index.scopes[binding.scope].kind == "function"
            and not binding.name.startswith("_")
            and all(
                site.kind == "annotation" and not site.simple_assignment
                for site in binding.declarations
            )
            and _unused(index, binding)
        ):
            yield Finding(
                binding.declarations[0].span,
                f"Local variable {binding.name!r} is annotated but never used",
            )


def _import_location_exemption(statement: ast.stmt, aliases: dict[str, str]) -> bool:
    def qualified(node: ast.expr) -> str:
        if isinstance(node, ast.Name):
            return aliases.get(node.id, "")
        if isinstance(node, ast.Attribute) and (owner := qualified(node.value)):
            return f"{owner}.{node.attr}"
        return ""

    if isinstance(statement, (ast.If, ast.Try, ast.TryStar, ast.With, ast.AsyncWith, ast.Match)):
        return True
    if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
        function = qualified(statement.value.func)
        owner, _, method = function.rpartition(".")
        return (
            function in {"os.putenv", "os.unsetenv"}
            or owner == "sys.path"
            and method in {"append", "clear", "extend", "insert", "pop", "remove", "reverse", "sort"}
            or owner == "os.environ"
            and method in {"clear", "pop", "popitem", "setdefault", "update"}
        )
    if isinstance(statement, (ast.Assign, ast.Delete)) and len(statement.targets) == 1:
        target = statement.targets[0]
    elif isinstance(statement, (ast.AnnAssign, ast.AugAssign)):
        target = statement.target
    else:
        return False
    if isinstance(target, ast.Subscript):
        return qualified(target.value) == "os.environ"
    if qualified(target) == "sys.path":
        return isinstance(statement, ast.AugAssign)
    return isinstance(statement, (ast.Assign, ast.AnnAssign)) and (
        qualified(target) == "os.environ"
        or isinstance(target, ast.Name) and target.id.startswith("__") and target.id.endswith("__")
    )


def _late_imports(context: RuleContext):
    aliases = {}
    crossed_boundary = False
    tree = context.tree
    statements = tree.body[1:] if ast.get_docstring(tree) is not None else tree.body
    for statement in statements:
        if isinstance(statement, (ast.Import, ast.ImportFrom)):
            if crossed_boundary:
                yield Finding(context.span(statement), "Module-level import follows executable code")
            elif isinstance(statement, ast.Import):
                for alias in statement.names:
                    first = alias.name.split(".", 1)[0]
                    aliases[alias.asname or first] = alias.name if alias.asname else first
            elif not statement.level:
                for alias in statement.names:
                    aliases[alias.asname or alias.name] = f"{statement.module}.{alias.name}"
        elif not crossed_boundary:
            crossed_boundary = not _import_location_exemption(statement, aliases)


def _inline_suites(context: RuleContext):
    tokens = context.tokens
    for node in ast.walk(context.tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for field in ("body", "orelse", "finalbody"):
            suite = getattr(node, field, None)
            if not isinstance(suite, list) or not suite or not isinstance(suite[0], ast.stmt):
                continue
            first = suite[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                if first.value.value is Ellipsis:
                    continue
            start = context.position(first.lineno, first.col_offset)
            index = bisect_left(tokens, start, key=lambda token: token.span.start)
            if index and tokens[index - 1].text == ":":
                yield Finding(tokens[index - 1].span, "Multiple statements on one line (colon)")


def _semicolons(context: RuleContext):
    for current, following in pairwise(context.tokens):
        if current.kind == "OP" and current.text == ";":
            trailing = following.kind in {"COMMENT", "DEDENT", "ENDMARKER", "NEWLINE", "NL"}
            yield current.span, trailing


def _multiple_statements(context: RuleContext):
    for span, trailing in _semicolons(context):
        if not trailing:
            yield Finding(span, "Multiple statements separated by a semicolon")


def _useless_semicolon(context: RuleContext):
    for span, trailing in _semicolons(context):
        if trailing:
            yield Finding(span, "Statement ends with an unnecessary semicolon")


def _bare_except(context: RuleContext):
    for node in ast.walk(context.tree):
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            start = context.position(node.lineno, node.col_offset)
            end = context.position(node.lineno, node.col_offset + len("except"))
            yield Finding(Span(start, end), "Do not use bare `except`")


def _lambda_assignment(context: RuleContext):
    for node in ast.walk(context.tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        elif isinstance(node, ast.AnnAssign):
            target = node.target
        else:
            continue
        if isinstance(target, ast.Name) and isinstance(node.value, ast.Lambda):
            start = context.position(node.lineno, node.col_offset)
            end = context.position(node.end_lineno, node.end_col_offset)
            yield Finding(Span(start, end), "Use a function definition for the assigned lambda")


def _assert_tuple(context: RuleContext):
    for node in ast.walk(context.tree):
        if isinstance(node, ast.Assert) and isinstance(node.test, ast.Tuple) and node.test.elts:
            yield Finding(context.span(node), "Assertion tests a tuple literal")


def _if_tuple(context: RuleContext):
    for node in ast.walk(context.tree):
        if isinstance(node, ast.If) and isinstance(node.test, ast.Tuple) and node.test.elts:
            yield Finding(context.span(node.test), "If condition tests a tuple literal")


def _constant_tuple(node: ast.expr) -> bool:
    return isinstance(node, ast.Tuple) and all(
        isinstance(item, ast.Constant) or _constant_tuple(item) for item in node.elts
    )


def _identity_literal(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return node.value is not None and node.value is not Ellipsis and type(node.value) is not bool
    return isinstance(node, (
        ast.List, ast.Set, ast.Dict, ast.ListComp, ast.SetComp, ast.DictComp,
    )) or _constant_tuple(node)


def _literal_identity(context: RuleContext):
    for node in ast.walk(context.tree):
        if isinstance(node, ast.Compare):
            operands = (node.left, *node.comparators)
            for operator, (left, right) in zip(node.ops, pairwise(operands), strict=True):
                if isinstance(operator, (ast.Is, ast.IsNot)) and (
                    _identity_literal(left) or _identity_literal(right)
                ):
                    replacement = "!=" if isinstance(operator, ast.IsNot) else "=="
                    yield Finding(context.span(node), f"Use `{replacement}` to compare constant literals")


def _raise_not_implemented(context: RuleContext):
    for node in ast.walk(context.tree):
        if isinstance(node, ast.Raise):
            exception = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
            if isinstance(exception, ast.Name) and exception.id == "NotImplemented":
                yield Finding(context.span(exception), "Check whether to raise NotImplementedError")


def _fstring_without_placeholders(context: RuleContext):
    tokens = context.tokens
    for node in ast.walk(context.tree):
        if not isinstance(node, ast.JoinedStr) or any(
            isinstance(value, ast.FormattedValue) for value in node.values
        ):
            continue
        expression = context.span(node)
        index = bisect_left(tokens, expression.start, key=lambda token: token.span.start)
        start = None
        while index < len(tokens) and tokens[index].span.start < expression.end:
            token = tokens[index]
            if token.kind == "FSTRING_START":
                start = token.span.start
            elif token.kind == "FSTRING_END" and start is not None:
                yield Finding(Span(start, token.span.end), "F-string has no placeholders")
                start = None
            index += 1


def _repeated_dictionary_literal(context: RuleContext):
    for node in ast.walk(context.tree):
        if not isinstance(node, ast.Dict):
            continue
        seen = set()
        for key in node.keys:
            if key is None:
                continue
            try:
                value = ast.literal_eval(key)
                repeated = value in seen
            except (ValueError, TypeError, SyntaxError):
                continue
            if repeated:
                yield Finding(context.span(key), "Repeated literal dictionary key")
            seen.add(value)


def _repeated_dictionary_name(context: RuleContext):
    for node in ast.walk(context.tree):
        if not isinstance(node, ast.Dict):
            continue
        seen = set()
        for key in node.keys:
            if isinstance(key, ast.Name):
                if key.id in seen:
                    yield Finding(context.span(key), f"Repeated dictionary key `{key.id}`")
                seen.add(key.id)


RUFF_STATEMENT_RULES = (
    Rule("F402", _import_shadowed_by_loop, requires={"bindings"}),
    Rule("F404", _late_future_import, requires={"parsed_tree"}),
    Rule("F406", _nested_wildcard_import, requires={"parsed_tree"}),
    Rule("F407", _unknown_future_feature, requires={"parsed_tree"}),
    Rule("E402", _late_imports, category="style", requires={"tree"}),
    Rule("E701", _inline_suites, category="style", requires={"tokens", "tree"}),
    Rule("E702", _multiple_statements, category="style", requires={"tokens"}),
    Rule("E703", _useless_semicolon, category="style", requires={"tokens"}),
    Rule("E722", _bare_except, requires={"tree"}),
    Rule("E731", _lambda_assignment, category="style", requires={"tree"}),
    *PERCENT_FORMAT_RULES,
    *BRACE_FORMAT_RULES,
    Rule("F541", _fstring_without_placeholders, requires={"tokens", "tree"}),
    Rule("F601", _repeated_dictionary_literal, requires={"tree"}),
    Rule("F602", _repeated_dictionary_name, requires={"tree"}),
    *STARRED_ASSIGNMENT_RULES,
    Rule("F631", _assert_tuple, requires={"tree"}),
    Rule("F632", _literal_identity, requires={"tree"}),
    Rule("F633", _print_redirection, requires={"bindings", "tree"}),
    Rule("F634", _if_tuple, requires={"tree"}),
    *STATEMENT_SCOPE_RULES,
    Rule("F842", _unused_annotations, requires={"bindings"}),
    Rule("F901", _raise_not_implemented, requires={"tree"}),
)

RUFF_WILDCARD_RULE = Rule("F405", _possibly_from_wildcard_import, requires={"bindings"})


RUFF_CORE_RULES = (
    Rule("F401", _unused_imports, requires={"bindings"}),
    Rule("F403", _wildcard_imports, requires={"imports"}),
    Rule("F811", _redefined_unused, requires={"bindings", "tokens"}),
    Rule("F821", _undefined_names, requires={"bindings"}),
    Rule("F822", _undefined_exports, requires={"bindings", "tree"}),
    Rule("F823", _undefined_local, requires={"bindings", "binding_availability"}),
    Rule("F841", _unused_locals, requires={"bindings"}),
)
