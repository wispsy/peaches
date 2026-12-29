"""Opt-in diagnostics for confirmed calls in an asynchronous function."""

import ast
from collections.abc import Iterator

from .bindings import QualifiedNames
from .rules import Finding, Rule, RuleContext

_TRIO_COROUTINES = {
    "trio.sleep", "trio.sleep_forever", "trio.lowlevel.checkpoint",
    "trio.lowlevel.checkpoint_if_cancelled", "trio.lowlevel.cancel_shielded_checkpoint",
}
_BLOCKING_HTTP = frozenset({
    "urllib.request.urlopen", "urllib3.request",
    *(f"{library}.{method}" for library in ("requests", "httpx")
      for method in ("request", "get", "options", "head", "post", "put", "patch", "delete")),
})
_PROCESS_START = frozenset({"os.popen", "subprocess.Popen"})
_PROCESS_RUN = frozenset({
    "os.posix_spawn", "os.posix_spawnp", "os.system", "subprocess.call",
    "subprocess.check_call", "subprocess.check_output", "subprocess.getoutput",
    "subprocess.getstatusoutput", "subprocess.run",
})
_PROCESS_WAIT = frozenset({"os.wait", "os.wait3", "os.wait4", "os.waitid", "os.waitpid"})
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_TIMEOUT_SCOPES = {"asyncio.timeout", "asyncio.timeout_at"}
_CANCEL_SCOPES = {
    "anyio.CancelScope", "anyio.fail_after", "anyio.move_on_after", "trio.CancelScope",
    "trio.fail_after", "trio.fail_at", "trio.move_on_after", "trio.move_on_at",
}
_CHECKPOINTS = (ast.Await, ast.AsyncWith, ast.AsyncFor, ast.Yield, ast.YieldFrom)


def _eager_children(node: ast.AST) -> Iterator[ast.AST]:
    """Visit expressions and suites evaluated in the enclosing frame."""
    if isinstance(node, _FUNCTIONS):
        decorators = () if isinstance(node, ast.Lambda) else node.decorator_list
        yield from (expr for expr in (*decorators, *node.args.defaults, *node.args.kw_defaults) if expr is not None)
    elif isinstance(node, ast.GeneratorExp):
        yield node.generators[0].iter
    elif isinstance(node, ast.AnnAssign):
        if node.value is not None:
            yield node.target
            yield node.value
    elif not isinstance(node, (ast.TypeAlias, ast.type_param)):
        yield from ast.iter_child_nodes(node)


def _async_nodes(node: ast.AST, active: bool = False) -> Iterator[ast.AST]:
    """Follow evaluation contexts, including eagerly evaluated definition defaults."""
    if active:
        yield node
    for child in _eager_children(node):
        yield from _async_nodes(child, active)
    if isinstance(node, _FUNCTIONS):
        body = (node.body,) if isinstance(node, ast.Lambda) else node.body
        for child in body:
            yield from _async_nodes(child, isinstance(node, ast.AsyncFunctionDef))


def _can_checkpoint(node: ast.AST) -> bool:
    if isinstance(node, _CHECKPOINTS) or isinstance(node, ast.comprehension) and node.is_async:
        return True
    return any(_can_checkpoint(child) for child in _eager_children(node))


def _checkpoint_free_scope(context: RuleContext) -> Iterator[Finding]:
    names = QualifiedNames(context.bindings, context.span)
    selected = _TIMEOUT_SCOPES if context.feature_version is None or context.feature_version >= 11 else set()
    for node in _async_nodes(context.tree):
        if isinstance(node, ast.AsyncWith):
            # Entering and exiting a later async manager can suspend inside earlier ones.
            scopes = selected
            items = node.items[-1:]
        elif isinstance(node, ast.With):
            scopes = _CANCEL_SCOPES
            items = node.items
        else:
            continue
        if any(_can_checkpoint(statement) for statement in node.body):
            continue
        for item in reversed(items):
            if item.optional_vars is not None and _can_checkpoint(item.optional_vars):
                break
            if isinstance(item.context_expr, ast.Call) and names.resolve(item.context_expr.func) in scopes:
                yield Finding(context.span(node), "Cancellation scope has no checkpoint")
                break
            if _can_checkpoint(item):
                break


def _discarded_trio_call(context: RuleContext) -> Iterator[Finding]:
    names = QualifiedNames(context.bindings, context.span)
    for node in _async_nodes(context.tree):
        match node:
            case ast.Expr(value=ast.Call(func=callee)):
                name = names.resolve(callee)
                if name in _TRIO_COROUTINES:
                    yield Finding(context.span(callee), f"Coroutine returned by {name} is discarded")


def _blocking_sleep(context: RuleContext) -> Iterator[Finding]:
    names = QualifiedNames(context.bindings, context.span)
    for node in _async_nodes(context.tree):
        if isinstance(node, ast.Call) and names.resolve(node.func) == "time.sleep":
            yield Finding(context.span(node.func), "Blocking time.sleep call in an async function")


def _blocking_open(context: RuleContext) -> Iterator[Finding]:
    names = QualifiedNames(context.bindings, context.span)
    for node in _async_nodes(context.tree):
        if not isinstance(node, ast.Call):
            continue
        callee = node.func
        if names.resolve(callee) in {"builtins.open", "io.open"} or (
            isinstance(callee, ast.Attribute) and callee.attr == "open"
            and isinstance(callee.value, ast.Call) and names.resolve(callee.value.func) == "pathlib.Path"
        ):
            yield Finding(context.span(callee), "Blocking file open in an async function")


def _blocking_calls(code: str, calls: frozenset[str], message: str) -> Rule:
    def evaluate(context: RuleContext) -> Iterator[Finding]:
        names = QualifiedNames(context.bindings, context.span)
        for node in _async_nodes(context.tree):
            if isinstance(node, ast.Call) and names.resolve(node.func) in calls:
                yield Finding(context.span(node.func), message)

    return Rule(code, evaluate, requires={"tree", "bindings"})


ASYNC_RULES = (
    Rule("ASYNC100", _checkpoint_free_scope, requires={"tree", "bindings"}),
    Rule("ASYNC105", _discarded_trio_call, requires={"tree", "bindings"}),
    _blocking_calls("ASYNC210", _BLOCKING_HTTP, "Blocking HTTP call in an async function"),
    _blocking_calls("ASYNC220", _PROCESS_START, "Blocking subprocess creation in an async function"),
    _blocking_calls("ASYNC221", _PROCESS_RUN, "Blocking process call in an async function"),
    _blocking_calls("ASYNC222", _PROCESS_WAIT, "Blocking process wait in an async function"),
    Rule("ASYNC230", _blocking_open, requires={"tree", "bindings"}),
    Rule("ASYNC251", _blocking_sleep, requires={"tree", "bindings"}),
)
