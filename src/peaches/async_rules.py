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


def _async_nodes(node: ast.AST, active: bool = False) -> Iterator[ast.AST]:
    """Follow evaluation contexts, including eagerly evaluated definition defaults."""
    if active:
        yield node
    match node:
        case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda():
            if active:
                decorators = () if isinstance(node, ast.Lambda) else node.decorator_list
                for expression in (*decorators, *node.args.defaults, *node.args.kw_defaults):
                    if expression is not None:
                        yield from _async_nodes(expression, active)
            body = (node.body,) if isinstance(node, ast.Lambda) else node.body
            for child in body:
                yield from _async_nodes(child, isinstance(node, ast.AsyncFunctionDef))
        case ast.GeneratorExp(generators=[first, *_]):
            yield from _async_nodes(first.iter, active)
        case ast.AnnAssign(target=target, value=value):
            if value is not None:
                yield from _async_nodes(target, active)
                yield from _async_nodes(value, active)
        case ast.TypeAlias() | ast.type_param():
            return
        case _:
            for child in ast.iter_child_nodes(node):
                yield from _async_nodes(child, active)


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
    Rule("ASYNC105", _discarded_trio_call, requires={"tree", "bindings"}),
    _blocking_calls("ASYNC210", _BLOCKING_HTTP, "Blocking HTTP call in an async function"),
    _blocking_calls("ASYNC220", _PROCESS_START, "Blocking subprocess creation in an async function"),
    _blocking_calls("ASYNC221", _PROCESS_RUN, "Blocking process call in an async function"),
    _blocking_calls("ASYNC222", _PROCESS_WAIT, "Blocking process wait in an async function"),
    Rule("ASYNC230", _blocking_open, requires={"tree", "bindings"}),
    Rule("ASYNC251", _blocking_sleep, requires={"tree", "bindings"}),
)
