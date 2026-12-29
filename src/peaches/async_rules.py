"""Opt-in diagnostics for confirmed calls in an asynchronous function."""

import ast
import math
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
_WAIT_OPTIONS = {"os.wait3": 0, "os.wait4": 1, "os.waitid": 2, "os.waitpid": 1}
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_TIMEOUT_SCOPES = {"asyncio.timeout", "asyncio.timeout_at"}
_CANCEL_SCOPES = {
    "anyio.CancelScope", "anyio.fail_after", "anyio.move_on_after", "trio.CancelScope",
    "trio.fail_after", "trio.fail_at", "trio.move_on_after", "trio.move_on_at",
}
_CHECKPOINTS = (ast.Await, ast.AsyncWith, ast.AsyncFor, ast.Yield, ast.YieldFrom)
_ASYNC_SLEEP = {"anyio.sleep", "trio.sleep"}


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


def _nonblocking_wait_flags(flags: ast.expr, names: QualifiedNames) -> bool:
    if isinstance(flags, ast.BinOp) and isinstance(flags.op, ast.BitOr):
        return _nonblocking_wait_flags(flags.left, names) or _nonblocking_wait_flags(flags.right, names)
    return names.resolve(flags) == "os.WNOHANG"


def _blocking_wait(context: RuleContext) -> Iterator[Finding]:
    names = QualifiedNames(context.bindings, context.span)
    for node in _async_nodes(context.tree):
        if not isinstance(node, ast.Call):
            continue
        name = names.resolve(node.func)
        if name != "os.wait":
            if name not in _WAIT_OPTIONS:
                continue
            index = _WAIT_OPTIONS[name]
            args = node.args[:index + 1]
            if (
                len(args) == index + 1 and not any(isinstance(arg, ast.Starred) for arg in args)
                and _nonblocking_wait_flags(args[index], names)
            ):
                continue
        yield Finding(context.span(node.func), "Process wait may block in an async function")


def _literal_sleep_checks(code: str, *, long_delay: bool) -> Rule:
    def evaluate(context: RuleContext) -> Iterator[Finding]:
        names = QualifiedNames(context.bindings, context.span)
        for node in _async_nodes(context.tree):
            if not isinstance(node, ast.Call) or names.resolve(node.func) not in _ASYNC_SLEEP:
                continue
            if len(node.args) == 1 and not node.keywords:
                argument = node.args[0]
            elif not node.args and len(node.keywords) == 1 and node.keywords[0].arg == "delay":
                argument = node.keywords[0].value
            else:
                continue
            if not isinstance(argument, ast.Constant) or type(argument.value) not in (int, float):
                continue
            delay = argument.value
            if isinstance(delay, float) and not math.isfinite(delay):
                continue
            if long_delay and delay > 86_400:
                yield Finding(context.span(node.func), "Async sleep exceeds 24 hours; use sleep_forever if intended")
            elif not long_delay and delay == 0:
                yield Finding(context.span(node.func), "Use an explicit checkpoint for a zero-second async sleep")

    return Rule(code, evaluate, requires={"tree", "bindings"})


ASYNC_RULES = (
    Rule("ASYNC100", _checkpoint_free_scope, requires={"tree", "bindings"}),
    Rule("ASYNC105", _discarded_trio_call, requires={"tree", "bindings"}),
    _literal_sleep_checks("ASYNC115", long_delay=False),
    _literal_sleep_checks("ASYNC116", long_delay=True),
    _blocking_calls("ASYNC210", _BLOCKING_HTTP, "Blocking HTTP call in an async function"),
    _blocking_calls("ASYNC220", _PROCESS_START, "Blocking subprocess creation in an async function"),
    _blocking_calls("ASYNC221", _PROCESS_RUN, "Blocking process call in an async function"),
    Rule("ASYNC222", _blocking_wait, requires={"tree", "bindings"}),
    Rule("ASYNC230", _blocking_open, requires={"tree", "bindings"}),
    Rule("ASYNC251", _blocking_sleep, requires={"tree", "bindings"}),
)
