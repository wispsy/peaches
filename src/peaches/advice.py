"""Opt-in source analysis for conditional implementation advice."""

import ast
from collections import defaultdict, deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import asdict, dataclass, replace
from functools import cached_property
from pathlib import Path

from parse_py3 import Span

from .analysis import (
    _ANALYSIS_CODE,
    Analysis,
    AnalysisSession,
    SourceContext,
    _analysis_requirements,
    _AnalysisContext,
)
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
from .bindings import BindingIndex, QualifiedNames
from .diagnostics import Diagnostic, SourceEdit
from .discovery import select_sources
from .edits import _plan_explicit
from .flow import BindingAvailability
from .python_versions import PythonVersionAdvice


class AdvisoryError(RuntimeError):
    """A trusted advisory could not be evaluated."""


@dataclass(frozen=True)
class AdvisoryContext(_AnalysisContext):
    """Source facts available to a trusted advisory evaluator."""

    include_proposals: bool = False

    _consumer = "Advisory"
    _error_type = AdvisoryError


@dataclass(frozen=True)
class Advisory:
    code: str
    evaluate: Callable[[AdvisoryContext], Iterable[Assessment]]
    requires: frozenset[Analysis] = frozenset()

    def __post_init__(self):
        if not _ANALYSIS_CODE.fullmatch(self.code):
            raise ValueError(f"Invalid advisory identifier: {self.code!r}")
        if not callable(self.evaluate):
            raise TypeError(f"Expected a callable for advisory {self.code}")
        object.__setattr__(
            self,
            "requires",
            _analysis_requirements(self.requires, f"advisory {self.code}"),
        )


@dataclass(frozen=True)
class FileAdvice:
    path: str
    diagnostics: tuple[Diagnostic, ...]
    assessments: tuple[Assessment, ...]


@dataclass(frozen=True)
class AdvicePreview:
    """A conditional alternative checked against its original source."""

    path: str
    code: str
    span: Span
    alternative: str
    diff: str | None
    problem: str | None = None


@dataclass(frozen=True)
class AdviceReport:
    files: tuple[FileAdvice, ...]
    previews: tuple[AdvicePreview, ...] | None = None

    @property
    def passed(self) -> bool:
        return all(
            diagnostic.severity != "error"
            for file in self.files
            for diagnostic in file.diagnostics
        ) and all(preview.problem is None for preview in self.previews or ())

    def to_dict(self, *, schema: int = 1) -> dict:
        """Serialize the versioned advice report."""
        if schema != 1:
            raise ValueError(f"Unsupported advice report schema: {schema}")
        payload = {"schema": schema, "passed": self.passed, "files": tuple(map(asdict, self.files))}
        if self.previews is not None:
            payload["previews"] = tuple(map(asdict, self.previews))
        return payload


def advise(
    paths: Iterable[str | Path] | str | Path | None = None,
    *,
    advisories: Iterable[Advisory] | None = None,
    feature_version: int | None = None,
    source_roots: Iterable[str | Path] | None = None,
    exclude: Iterable[str] | None = None,
    config: str | Path | None = None,
    include_proposals: bool = False,
    preview: bool = False,
) -> AdviceReport:
    """Return evidence and conditional alternatives without executing source."""
    selected = tuple(
        sorted(
            BUILTIN_ADVISORIES if advisories is None else advisories,
            key=lambda item: item.code,
        )
    )
    if len({item.code for item in selected}) != len(selected):
        raise ValueError("Duplicate advisory identifiers")
    selection = select_sources(
        paths,
        source_roots=source_roots,
        exclude=exclude,
        feature_version=feature_version,
        config=config,
    )
    versions = PythonVersionAdvice.from_selection(selection) if advisories is None else None
    session = AnalysisSession(selection)
    if preview:
        files = []
        previews = []
        for path, raw, file in session.files_for_editing():
            findings = advise_file(file, selected, versions, include_proposals=True)
            files.append(findings)
            for assessment in findings.assessments:
                for alternative in assessment.alternatives:
                    if alternative.edits:
                        diff = problem = None
                        try:
                            plan = _plan_explicit(path, raw, file, alternative.edits, allow_unsafe=True)
                            plan._check_current()
                            diff = plan.diff
                        except (ValueError, OSError) as error:
                            problem = str(error)
                        previews.append(AdvicePreview(
                            file.path, assessment.code, assessment.observation.span,
                            alternative.id, diff, problem,
                        ))
        return replace(advice_report(files, versions), previews=tuple(previews))
    return advice_report(
        (
            advise_file(file, selected, versions, include_proposals=include_proposals)
            for file in session.files()
        ),
        versions,
    )


def advice_report(
    files: Iterable[FileAdvice], versions: PythonVersionAdvice | None
) -> AdviceReport:
    source_files = tuple(files)
    if versions is not None and any(versions.applies_to(file.path) for file in source_files):
        assessments = tuple(versions.for_project())
        if assessments:
            return AdviceReport((*source_files, FileAdvice(versions.config.as_posix(), (), assessments)))
    return AdviceReport(source_files)


def advise_file(
    file: SourceContext,
    selected: tuple[Advisory, ...],
    versions: PythonVersionAdvice | None = None,
    *,
    include_proposals: bool = False,
) -> FileAdvice:
    assessments = list(_evaluate_advisories(file, selected, include_proposals))
    if versions is not None:
        assessments.extend(versions.for_source(file))
    assessments = sorted(
        assessments,
        key=lambda item: (item.observation.span.start, item.code),
    )
    return FileAdvice(file.path, file.diagnostics, tuple(assessments))


def _evaluate_advisories(
    file: SourceContext, advisories: tuple[Advisory, ...], include_proposals: bool,
) -> Iterator[Assessment]:
    if file.diagnostics:
        return
    for advisory in advisories:
        try:
            context = AdvisoryContext(file, advisory.requires, include_proposals)
            for assessment in advisory.evaluate(context):
                if (
                    not isinstance(assessment, Assessment)
                    or assessment.code != advisory.code
                ):
                    raise ValueError(
                        f"Expected an Assessment with code {advisory.code}"
                    )
                span = assessment.observation.span
                if span.start > span.end or any(
                    file.position(point.line, point.byte_column) != point
                    for point in (span.start, span.end)
                ):
                    raise ValueError("Observation span lies outside the source")
                yield assessment
        except Exception as error:
            raise AdvisoryError(
                f"{advisory.code} failed on {file.path}: {error}"
            ) from error


@dataclass(frozen=True)
class _LocalCallSites:
    definitions: dict[Span, ast.FunctionDef | ast.Lambda]
    indirect_bindings: set[tuple[int | None, str]]
    after_loops: dict[ast.For, ast.stmt]


class _LocalCalls:
    """Index direct calls and the definitions visible to the reaching analysis."""

    def __init__(self, context: AdvisoryContext, tree: ast.Module):
        self.context = context
        self.file = context._source
        self.tree = tree

    @cached_property
    def references(self):
        return _binding_sites(self.context.bindings)

    @cached_property
    def reaching(self):
        return {fact.reference.span: fact for fact in self.context.binding_availability}

    @cached_property
    def _sites(self):
        definitions = {}
        direct_reads = set()
        after_loops = {}
        for node in ast.walk(self.tree):
            if isinstance(node, ast.FunctionDef) and not (node.decorator_list or node.type_params):
                definitions[self.file.span(node)] = node
            elif (
                isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Lambda)
            ):
                definitions[self.file.span(node.targets[0])] = node.value
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                direct_reads.add(self.file.span(node.func))
            for _, children in ast.iter_fields(node):
                if isinstance(children, list):
                    for child, following in zip(children, children[1:]):
                        if isinstance(child, ast.For) and isinstance(following, ast.stmt):
                            after_loops[child] = following
        indirect = {
            (read.owner, read.name) for read in self.context.bindings.references
            if read.span not in direct_reads
        }
        indirect.update(
            (site.owner, site.name) for site in self.context.bindings.declarations
            if site.owner is not None and site.owner != site.scope
        )
        return _LocalCallSites(definitions, indirect, after_loops)

    def value(self, expression: ast.expr | None) -> ast.FunctionDef | ast.Lambda | None:
        if isinstance(expression, ast.Lambda):
            return expression
        if isinstance(expression, ast.Name):
            fact = self.reaching.get(self.file.span(expression))
            if fact is not None and fact.status == "bound" and len(fact.definitions) == 1:
                return self._sites.definitions.get(fact.definitions[0])
        return None

    def invocation(self, call: ast.Call) -> tuple[ast.FunctionDef | ast.Lambda, tuple[ast.AST, ...]] | None:
        if call.args or call.keywords:
            return None
        if isinstance(call.func, ast.Name):
            if self.references.get(self.file.span(call.func)) in self._sites.indirect_bindings:
                return None
        function = self.value(call.func)
        if function is None:
            return None
        args = function.args
        if (
            len(args.defaults) != len(args.posonlyargs) + len(args.args)
            or None in args.kw_defaults
            or any(isinstance(node, (ast.Yield, ast.YieldFrom)) for node in ast.walk(function))
        ):
            return None
        return function, tuple(_callable_body(function))

    def following(self, loop: ast.For) -> ast.stmt | None:
        return self._sites.after_loops.get(loop)


def _assess(context: AdvisoryContext) -> Iterator[Assessment]:
    file = context._source
    tree = file._session_tree
    assert tree is not None
    calls = _LocalCalls(context, tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.For) and isinstance(node.iter, ast.ListComp) and _synchronous(node.iter):
            yield _eager_loop(file, node, calls, propose_generator=context.include_proposals)
    yield from _materialized_loops(context, tree, calls)


def _synchronous(comprehension: ast.ListComp) -> bool:
    return not any(
        isinstance(part, ast.Await)
        or (isinstance(part, ast.comprehension) and part.is_async)
        for part in ast.walk(comprehension)
    )


def _binding_sites(index: BindingIndex) -> dict:
    declared = {(item.scope, item.name) for item in index.bindings}
    sites = {
        item.span: (item.owner, item.name)
        for item in index.references
        if (item.owner, item.name) in declared
    }
    sites.update(
        (declaration.span, (binding.scope, binding.name))
        for binding in index.bindings for declaration in binding.declarations
    )
    return sites


def _materialized_loops(
    context: AdvisoryContext, tree: ast.Module, calls: _LocalCalls,
) -> Iterator[Assessment]:
    file = context._source
    bindings = None
    parents = None
    for parent in ast.walk(tree):
        for _, body in ast.iter_fields(parent):
            if not isinstance(body, list):
                continue
            for position, assignment in enumerate(body):
                if (
                    not isinstance(assignment, ast.Assign)
                    or len(assignment.targets) != 1
                    or not isinstance(assignment.targets[0], ast.Name)
                    or not isinstance(assignment.value, ast.ListComp)
                    or not _synchronous(assignment.value)
                ):
                    continue
                target = assignment.targets[0]
                following = body[position + 1 :]
                if not following or not isinstance(following[0], (ast.Assign, ast.For)):
                    continue
                if bindings is None:
                    index = context.bindings
                    bindings = {
                        item.declarations[0].span: item
                        for item in index.bindings if len(item.declarations) == 1
                    }
                    reaching = calls.reaching
                    reads_by_name = defaultdict(set)
                    for read in index.references:
                        reads_by_name[read.owner, read.name].add(read.span)
                target_span = file.span(target)
                binding = bindings.get(target_span)
                if binding is None or index.scopes[binding.scope].kind != "function":
                    continue

                definitions = {target_span}
                names = {binding.name}
                copies = []
                loops = []
                for statement in following:
                    if (
                        not loops
                        and isinstance(statement, ast.Assign)
                        and len(statement.targets) == 1
                        and isinstance(statement.targets[0], ast.Name)
                        and isinstance(statement.value, ast.Name)
                        and _reaches_collection(file.span(statement.value), reaching, definitions)
                    ):
                        alias_span = file.span(statement.targets[0])
                        alias = bindings.get(alias_span)
                        if alias is None or alias.scope != binding.scope:
                            break
                        definitions.add(alias_span)
                        names.add(alias.name)
                        copies.append(statement)
                    elif (
                        isinstance(statement, ast.For)
                        and isinstance(statement.iter, ast.Name)
                        and _reaches_collection(file.span(statement.iter), reaching, definitions)
                    ):
                        loops.append(statement)
                    else:
                        break
                if not loops:
                    continue

                traversals = {file.span(loop.iter) for loop in loops}
                copy_reads = {file.span(copy.value) for copy in copies}
                reads = {span for name in names for span in reads_by_name[binding.scope, name]}
                unresolved = {span for name in names for span in reads_by_name[None, name]}
                other_reads = sorted(
                    (reads - traversals - copy_reads) | unresolved, key=lambda span: span.start,
                )
                details = []
                if copies:
                    details.append(Evidence(
                        "collection-alias", "This local assignment copies a reference to the same list.",
                        file.span(copies[0]),
                    ))
                if other_reads:
                    if parents is None:
                        parents = {
                            file.span(child): (child, owner)
                            for owner in ast.walk(tree) for child in ast.iter_child_nodes(owner)
                            if isinstance(child, ast.Attribute)
                            or isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load)
                        }
                    details.extend(_collection_uses(file, parents, other_reads, reaching, definitions))
                yield _eager_loop(
                    file, loops[0], calls, materialized=assignment.value,
                    traversals=loops, other_reads=other_reads, collection_details=details,
                )


def _reaches_collection(span, reaching, definitions):
    fact = reaching.get(span)
    return (
        fact is not None and fact.status == "bound" and len(fact.definitions) == 1
        and fact.definitions[0] in definitions
    )


def _collection_uses(file, parents, reads, reaching, definitions):
    """Record observed uses of a list at sites with a unique reaching copy."""
    list_methods = {"append", "clear", "extend", "insert", "pop", "remove", "reverse", "sort"}
    found = {}
    for span in reads:
        if not _reaches_collection(span, reaching, definitions) or span not in parents:
            continue
        value, owner = parents[span]
        if (
            isinstance(owner, ast.Subscript) and owner.value is value
            and isinstance(owner.ctx, (ast.Store, ast.Del))
        ):
            found.setdefault("collection-write", Evidence(
                "collection-write", "This statement can write or delete an item in the same list.",
                file.span(owner),
            ))
        elif isinstance(owner, ast.Attribute) and owner.attr in list_methods:
            # A method reference alone does not mutate the collection.
            call = parents.get(file.span(owner))
            if call is not None and isinstance(call[1], ast.Call) and call[1].func is owner:
                found.setdefault("collection-write", Evidence(
                    "collection-write", "This call can mutate the same list.", file.span(call[1]),
                ))
        elif isinstance(owner, (ast.Return, ast.Yield)):
            found.setdefault("collection-escape", Evidence(
                "collection-escape", "This site can expose the same list to the caller.",
                file.span(owner),
            ))
        elif isinstance(owner, ast.keyword) or isinstance(owner, ast.Call) and value in owner.args:
            found.setdefault("collection-escape", Evidence(
                "collection-escape", "A call receives the same list and may retain or mutate it.",
                span,
            ))
    return found.values()


def _parameter_defaults(node: ast.Lambda | ast.FunctionDef) -> Iterator[ast.expr]:
    return (value for value in (*node.args.defaults, *node.args.kw_defaults) if value is not None)


def _expression_nodes(node: ast.AST) -> Iterator[ast.AST]:
    """Visit expression sites evaluated without entering a deferred body."""
    yield node
    if isinstance(node, ast.Lambda):
        children = _parameter_defaults(node)
    elif isinstance(node, ast.GeneratorExp):
        children = (node.generators[0].iter,)
    else:
        children = ast.iter_child_nodes(node)
    for child in children:
        yield from _expression_nodes(child)


def _producer_nodes(comprehension: ast.ListComp) -> Iterator[ast.AST]:
    """Visit expression sites that may run as items are produced."""
    for index, generator in enumerate(comprehension.generators):
        if index:
            yield from _expression_nodes(generator.iter)
        for expression in (generator.target, *generator.ifs):
            yield from _expression_nodes(expression)
    yield from _expression_nodes(comprehension.elt)


def _body_nodes(
    node: ast.AST, *, nested_loop: bool = False
) -> Iterator[tuple[ast.AST, bool]]:
    if isinstance(node, ast.expr):
        yield from ((expression, nested_loop) for expression in _expression_nodes(node))
        return
    yield node, nested_loop
    if isinstance(
        node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    ):
        return
    inner_loop = isinstance(node, (ast.For, ast.AsyncFor, ast.While))
    for field, value in ast.iter_fields(node):
        in_loop = nested_loop or (inner_loop and field == "body")
        if isinstance(value, ast.AST):
            yield from _body_nodes(value, nested_loop=in_loop)
        elif isinstance(value, list):
            for child in value:
                if isinstance(child, ast.AST):
                    yield from _body_nodes(child, nested_loop=in_loop)


def _loop_item_values(
    file: SourceContext, target: ast.Name, body: Sequence[tuple[ast.AST, bool]],
    reaching: dict[Span, BindingAvailability],
) -> set[Span]:
    """Find values that carry the item through local copies and tuple literals."""
    carried_to = defaultdict(list)
    for node, _ in body:
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            span = file.span(node)
            fact = reaching.get(span)
            if fact is not None and fact.status == "bound" and len(fact.definitions) == 1:
                definition, = fact.definitions
                carried_to[definition].append(span)
        elif isinstance(node, ast.Tuple) and isinstance(node.ctx, ast.Load):
            span = file.span(node)
            for element in node.elts:
                if isinstance(element, (ast.Name, ast.Tuple)):
                    carried_to[file.span(element)].append(span)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, (ast.Name, ast.Tuple)):
            span = file.span(node.value)
            destinations = node.targets if isinstance(node, ast.Assign) else (node.target,)
            for destination in destinations:
                if isinstance(destination, ast.Name):
                    carried_to[span].append(file.span(destination))

    pending = [file.span(target)]
    known = set(pending)
    while pending:
        for span in carried_to.get(pending.pop(), ()):
            if span not in known:
                known.add(span)
                pending.append(span)
    return known


def _carries_loop_item(file: SourceContext, node: ast.AST | None, values: set[Span]) -> bool:
    if isinstance(node, (ast.List, ast.Tuple)) and isinstance(node.ctx, ast.Load):
        return any(_carries_loop_item(file, element, values) for element in node.elts)
    if isinstance(node, ast.Dict) and all(isinstance(key, ast.Constant) for key in node.keys):
        if len({key.value for key in node.keys}) == len(node.keys):
            return any(_carries_loop_item(file, value, values) for value in node.values)
    return isinstance(node, (ast.Name, ast.Lambda)) and file.span(node) in values


def _callable_body(function):
    suite = (function.body,) if isinstance(function, ast.Lambda) else function.body
    return (node for statement in suite for node, _ in _body_nodes(statement))


def _item_cells(references, item_values):
    return {
        binding for span in item_values
        if (binding := references.get(span)) is not None and binding[0] != 0
    }


def _captured_read(file, nodes, references, cells):
    return next((
        node for node in nodes
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
        and references.get(file.span(node)) in cells
    ), None)


def _explicit_writes(nodes):
    for node in nodes:
        if isinstance(node, (ast.Assign, ast.Delete)):
            yield from node.targets
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)) and node.value is not None:
            yield node.target


def _local_call_evidence(
    file: SourceContext, loop: ast.For, body: Sequence[tuple[ast.AST, bool]],
    calls: _LocalCalls, producer_reads: dict, item_values: set[Span],
) -> Iterator[Evidence]:
    references = calls.references
    cells = _item_cells(references, item_values)
    following = calls.following(loop) if cells else None
    candidates = [(node, True) for node, _ in body if isinstance(node, ast.Call)]
    if following is not None:
        candidates.extend((node, False) for node, _ in _body_nodes(following) if isinstance(node, ast.Call))

    found = {}
    for call, consumes_items in candidates:
        invocation = calls.invocation(call)
        if invocation is None:
            continue
        function, nodes = invocation
        read = _captured_read(file, nodes, references, cells)
        if read is not None:
            found.setdefault("local-cell-call", Evidence(
                "local-cell-call", "This direct local call can read the current value of a captured cell.",
                file.span(call),
            ))
            found.setdefault("local-cell-source", Evidence(
                "local-cell-source", f"The invoked body contains a read of the outer binding {read.id!r}.",
                file.span(read),
            ))
        default = next((
            value for value in _parameter_defaults(function)
            if _carries_loop_item(file, value, item_values)
        ), None)
        if default is not None:
            found.setdefault("local-default-call", Evidence(
                "local-default-call", "This direct local call takes an omitted argument from its stored default.",
                file.span(call),
            ))
            found.setdefault("local-default-source", Evidence(
                "local-default-source", "The default can capture a produced item when the callable is created.",
                file.span(default),
            ))
        if consumes_items and "local-call-write" not in found:
            for target in _explicit_writes(nodes):
                receiver = target.value if isinstance(target, (ast.Attribute, ast.Subscript)) else target
                if isinstance(receiver, ast.Name):
                    source = producer_reads.get(references.get(file.span(receiver)))
                    if source is not None:
                        found.update({
                            "local-call-write": Evidence(
                                "local-call-write", "The invoked body can write or delete through this binding.",
                                file.span(target),
                            ),
                            "local-call-site": Evidence(
                                "local-call-site", "The loop body can invoke the local writer here.",
                                file.span(call),
                            ),
                            "local-call-producer": Evidence(
                                "local-call-producer", "Item production reads the same lexical binding.",
                                file.span(source),
                            ),
                        })
                        break

    if cells:
        for statement, _ in body:
            if not isinstance(statement, (ast.Return, ast.Yield)):
                continue
            escaped = calls.value(statement.value)
            if escaped is not None and _captured_read(file, _callable_body(escaped), references, cells):
                found["local-closure-escape"] = Evidence(
                    "local-closure-escape", "This site can expose a closure that reads a captured cell when invoked later.",
                    file.span(statement),
                )
                break
    yield from found.values()


def _item_cell_read(
    file: SourceContext, body: Sequence[tuple[ast.AST, bool]], references: dict,
    item_values: set[Span],
) -> Evidence | None:
    cells = _item_cells(references, item_values)
    if not cells:
        return None
    callable_nodes = (ast.Lambda, ast.FunctionDef, ast.AsyncFunctionDef)
    pending = deque(node for node, _ in body if isinstance(node, callable_nodes))
    while pending:
        closure = pending.popleft()
        suite = (closure.body,) if isinstance(closure, ast.Lambda) else closure.body
        for statement in suite:
            for node, _ in _body_nodes(statement):
                if isinstance(node, callable_nodes):
                    pending.append(node)
                elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                    span = file.span(node)
                    if references.get(span) in cells:
                        return Evidence(
                            "item-cell-read",
                            f"This closure reads the cell for {node.id!r}, which can hold a produced item.",
                            span,
                        )
    return None


def _loop_evidence(
    file: SourceContext, loop: ast.For, comprehension: ast.ListComp, calls: _LocalCalls,
) -> Iterator[Evidence]:
    references, reaching = calls.references, calls.reaching
    body = [item for stmt in loop.body for item in _body_nodes(stmt)]
    for kind, statement in (
        (ast.Break, "This break can exit the loop before it consumes all items."),
        (
            ast.Return,
            "This return can end the function before the loop consumes all items.",
        ),
        (
            ast.Raise,
            "This raise can end iteration if the exception propagates outside the loop.",
        ),
    ):
        node = next(
            (
                node
                for node, nested in body
                if isinstance(node, kind) and (kind is not ast.Break or not nested)
            ),
            None,
        )
        if node is not None:
            yield Evidence(kind.__name__.lower(), statement, file.span(node))

    first_iterable = comprehension.generators[0].iter
    input_nodes = tuple(_expression_nodes(first_iterable))
    producer_nodes = tuple(_producer_nodes(comprehension))
    for nodes, key, statement in (
        (input_nodes, "input-call", "The first iterable expression contains a call that can run before iteration."),
        (producer_nodes, "producer-call",
         "Item production contains a call that can move into iteration with a generator."),
    ):
        call = next((node for node in nodes if isinstance(node, ast.Call)), None)
        if call is not None:
            yield Evidence(key, statement, file.span(call))

    consumer = next((node for node, _ in body if isinstance(node, ast.Call)), None)
    if consumer is not None:
        yield Evidence(
            "consumer-call",
            "The loop body contains a call that can run while items are consumed.",
            file.span(consumer),
        )

    input_bindings = {
        references[file.span(node)]
        for node in input_nodes
        if isinstance(node, ast.Name)
        and isinstance(node.ctx, ast.Load)
        and file.span(node) in references
    }
    shared_name = next(
        (
            node
            for node, _ in body
            if isinstance(node, ast.Name)
            and isinstance(node.ctx, ast.Load)
            and references.get(file.span(node)) in input_bindings
        ),
        None,
    )
    if shared_name is not None:
        yield Evidence(
            "shared-name",
            f"The first input and loop body read the same lexical binding {shared_name.id!r}. "
            "Check whether the body changes state used by the input.",
            file.span(shared_name),
        )

    producer_reads = {}
    for node in producer_nodes:
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            binding = references.get(file.span(node))
            if binding is not None:
                producer_reads.setdefault(binding, node)
    for node, _ in body:
        if (
            isinstance(node, (ast.Attribute, ast.Subscript))
            and isinstance(node.ctx, (ast.Store, ast.Del))
            and isinstance(node.value, ast.Name)
            and (read := producer_reads.get(references.get(file.span(node.value)))) is not None
        ):
            yield Evidence(
                "producer-state",
                f"Item production reads the lexical binding {read.id!r}.",
                file.span(read),
            )
            yield Evidence(
                "consumer-write",
                "The loop body writes or deletes an attribute or item through the same binding.",
                file.span(node),
            )
            break

    if (
        len(comprehension.generators) == 1
        and isinstance(first_iterable, ast.Tuple)
        and not any(isinstance(item, ast.Starred) for item in first_iterable.elts)
    ):
        yield Evidence(
            "literal-bound",
            f"The tuple input caps the number of produced items at {len(first_iterable.elts)}.",
            file.span(first_iterable),
        )

    item_values = set()
    if isinstance(loop.target, ast.Name):
        default_nodes = [
            (expression, nested)
            for node, nested in body if isinstance(node, ast.FunctionDef)
            for default in _parameter_defaults(node)
            for expression in _expression_nodes(default)
        ]
        item_values = _loop_item_values(file, loop.target, [*body, *default_nodes], reaching)
    yield from _local_call_evidence(file, loop, body, calls, producer_reads, item_values)
    if item_values:
        if (cell_read := _item_cell_read(file, body, references, item_values)) is not None:
            yield cell_read
        captures = set()
        for node, _ in body:
            if not isinstance(node, ast.Lambda):
                continue
            default = next(
                (value for value in _parameter_defaults(node) if _carries_loop_item(file, value, item_values)),
                None,
            )
            if default is not None:
                if not captures:
                    yield Evidence(
                        "item-capture",
                        "This lambda can capture a produced item in a default when it is created.",
                        file.span(default),
                    )
                captures.add(file.span(node))
        # A function's defaults can be replaced after its creation.
        item_values.update(captures)
        for node, _ in body:
            if (
                not isinstance(node, (ast.Assign, ast.AnnAssign))
                or not _carries_loop_item(file, node.value, item_values)
            ):
                continue
            destinations = node.targets if isinstance(node, ast.Assign) else (node.target,)
            store = next(
                (item for item in destinations if isinstance(item, (ast.Attribute, ast.Subscript))),
                None,
            )
            if store is not None:
                yield Evidence(
                    "retention-store",
                    "An attribute or item assignment can store a value carrying a produced item.",
                    file.span(store),
                )
                break
        retention_call = next(
            (
                node
                for node, _ in body
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"append", "add"}
                and len(node.args) == 1
                and _carries_loop_item(file, node.args[0], item_values)
            ),
            None,
        )
        if retention_call is not None:
            yield Evidence(
                "retention-call",
                "An append or add call can receive a value carrying a produced item.",
                file.span(retention_call),
            )
        yield from _item_escape_evidence(file, body, item_values, retention_call)


def _item_escape_evidence(
    file: SourceContext, body: Sequence[tuple[ast.AST, bool]], item_values: set[Span],
    retention_call: ast.Call | None,
) -> Iterator[Evidence]:
    escapes = {}
    for node, _ in body:
        if isinstance(node, (ast.Return, ast.Yield)) and node.value is not None:
            if _carries_loop_item(file, node.value, item_values):
                if isinstance(node, ast.Return):
                    escapes.setdefault("item-return", Evidence(
                        "item-return", "This return can pass a value carrying a produced item to the caller.",
                        file.span(node.value),
                    ))
                else:
                    escapes.setdefault("item-yield", Evidence(
                        "item-yield", "This yield can expose a value carrying a produced item.",
                        file.span(node.value),
                    ))
        elif isinstance(node, ast.Call) and node is not retention_call and "item-call" not in escapes:
            arguments = (*node.args, *(keyword.value for keyword in node.keywords if keyword.arg is not None))
            for argument in arguments:
                if _carries_loop_item(file, argument, item_values):
                    escapes["item-call"] = Evidence(
                        "item-call", "This call can receive a value carrying a produced item.",
                        file.span(argument),
                    )
                    break
    yield from escapes.values()


def _generator_proposal(file: SourceContext, span: Span) -> tuple[SourceEdit, ...]:
    opening = file.position(span.start.line, span.start.byte_column + 1)
    closing = file.position(span.end.line, span.end.byte_column - 1)
    return (
        SourceEdit(Span(span.start, opening), "(", "[", "unsafe"),
        SourceEdit(Span(closing, span.end), ")", "]", "unsafe"),
    )


def _eager_loop(
    file: SourceContext,
    loop: ast.For,
    calls: _LocalCalls,
    *,
    materialized: ast.ListComp | None = None,
    traversals: Sequence[ast.For] = (),
    other_reads: Sequence[Span] = (),
    collection_details: Sequence[Evidence] = (),
    propose_generator: bool = False,
) -> Assessment:
    comprehension = loop.iter if materialized is None else materialized
    assert isinstance(comprehension, ast.ListComp)
    span = file.span(comprehension)
    details = [*_loop_evidence(file, loop, comprehension, calls), *collection_details]
    conditions = ("order", "early-exit", "retention")
    assumptions = []
    generator_risks = []
    evidence_ids = {item.id for item in details}
    if "consumer-write" in evidence_ids:
        generator_risks.append(Claim(
            "With a generator, subsequent item production may read state after this write or deletion.",
            Certainty.INFERRED, ("producer-state", "consumer-write"),
        ))
    if "local-call-write" in evidence_ids:
        generator_risks.append(Claim(
            "Subsequent item production can read shared state after the local call changes it.",
            Certainty.INFERRED, ("local-call-producer", "local-call-site", "local-call-write"),
        ))
    if "local-cell-call" in evidence_ids:
        generator_risks.append(Claim(
            "The invoked closure can observe a rebinding of its cell before the call.",
            Certainty.INFERRED, ("local-cell-source", "local-cell-call"),
        ))
    if "retention-store" in evidence_ids:
        generator_risks.append(Claim(
            "The destination of the assignment may retain a reference to the produced item.",
            Certainty.INFERRED, ("retention-store",),
        ))
    if "item-call" in evidence_ids:
        generator_risks.append(Claim(
            "The called code may retain the produced item after the call returns.",
            Certainty.INFERRED, ("item-call",),
        ))
    if "item-capture" in evidence_ids:
        generator_risks.append(Claim(
            "The lambda's default can keep the produced item alive after the iteration ends.",
            Certainty.INFERRED, ("item-capture",),
        ))
    if "item-cell-read" in evidence_ids:
        generator_risks.append(Claim(
            "A later assignment to the cell can change what the closure reads.",
            Certainty.INFERRED, ("item-cell-read",),
        ))
    if "producer-call" in evidence_ids:
        consumer_site = "consumer-call" if "consumer-call" in evidence_ids else "loop"
        effect_risks = (
            Claim(
                "A generator can interleave this producer call with execution of the loop body.",
                Certainty.INFERRED, ("producer-call", consumer_site),
            ),
            Claim(
                "If this producer call raises on a later item, earlier iterations may have run.",
                Certainty.INFERRED, ("producer-call", "loop"),
            ),
        )
    else:
        effect_risks = (Claim(
            "Loop side effects can interleave with item production. An exception may arrive after the loop has already processed some items.",
            Certainty.INFERRED, ("list", "loop"),
        ),)
    if materialized is not None:
        conditions += ("single-consumption",)
        assumptions.append(Assumption(
            "single-consumption",
            "The collection is traversed once and no other operation needs the materialized list.",
        ))
        if len(traversals) > 1:
            details.append(Evidence(
                "repeated-traversal", "Another loop reads the same materialized list.",
                file.span(traversals[1].iter),
            ))
            generator_risks.append(Claim(
                "A shared generator can be exhausted when a later traversal starts.",
                Certainty.INFERRED, ("repeated-traversal",),
            ))
        if other_reads:
            details.append(Evidence(
                "other-use", "The list or one of its aliases is read outside these traversals. Check how that use depends on the list.",
                other_reads[0],
            ))
    recommendation = Recommendation(
        "Consider a generator expression after checking evaluation order and early exits.",
        "generator",
        conditions,
    )
    if any(item.id in {"break", "return"} for item in details):
        recommendation = Recommendation(
            "Keep eager evaluation if every item must be produced even when the loop exits early.",
            "eager",
            ("eager-required",),
        )
    if len(traversals) > 1 or other_reads:
        assumptions.append(Assumption(
            "needs-materialization",
            "Later traversal or another consumer needs the materialized values.",
        ))
        recommendation = Recommendation(
            "Keep the materialized list if later traversals or other uses need its contents.",
            "eager",
            ("needs-materialization",),
        )
    return Assessment(
        "PCH201",
        Observation(
            "This for loop iterates over a list comprehension."
            if materialized is None else "A list comprehension is assigned before adjacent iteration.",
            span,
        ),
        evidence=(
            Evidence("list", "The iterable expression constructs a list.", span),
            Evidence(
                "loop",
                "The loop consumes the list directly."
                if materialized is None else "The loop consumes the named list.",
                file.span(loop),
            ),
            *details,
        ),
        assumptions=(
            Assumption(
                "order",
                "Moving item production between loop iterations preserves required behavior.",
            ),
            Assumption(
                "early-exit",
                "Skipping unconsumed work after an early exit is acceptable.",
            ),
            Assumption(
                "retention",
                "The workload benefits from avoiding list storage and the consumer retains few items.",
            ),
            Assumption(
                "eager-required",
                "Item production must finish before consumption, even if the loop exits early.",
            ),
            *assumptions,
        ),
        consequences=(
            Claim(
                "The list is built before the loop body runs and stores a reference for each produced item.",
                Certainty.ESTABLISHED,
                ("list", "loop"),
            ),
        ),
        alternatives=(
            Alternative(
                "generator",
                "Use a generator expression as the loop iterable.",
                advantages=(
                    Claim(
                        "Producing items on demand can reduce peak memory.",
                        Certainty.INFERRED,
                        ("list", "loop"),
                        ("retention",),
                    ),
                ),
                disadvantages=(
                    Claim(
                        "The effect on runtime is workload-dependent and has not been measured.",
                        Certainty.UNKNOWN,
                    ),
                ),
                preconditions=conditions,
                risks=(
                    *effect_risks,
                    Claim(
                        "A break or other early exit can leave later items unevaluated.",
                        Certainty.INFERRED,
                        ("list", "loop"),
                    ),
                    *generator_risks,
                ),
                edits=_generator_proposal(file, span) if propose_generator else (),
            ),
            Alternative(
                "eager",
                "Keep the list comprehension.",
                advantages=(
                    Claim(
                        "All items are produced before the first loop iteration if construction succeeds.",
                        Certainty.ESTABLISHED,
                        ("list", "loop"),
                    ),
                ),
                disadvantages=(
                    Claim(
                        "The list stores references to all produced items before consumption starts.",
                        Certainty.ESTABLISHED,
                        ("list", "loop"),
                    ),
                ),
            ),
        ),
        recommendation=recommendation,
    )


def _assess_reductions(context: AdvisoryContext) -> Iterator[Assessment]:
    file = context._source
    tree = file._session_tree
    assert tree is not None
    reducers = {"sum", "min", "max", "any", "all"}
    names = None
    for call in ast.walk(tree):
        if (
            not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name)
            or call.func.id not in reducers or not call.args
            or not isinstance(call.args[0], ast.ListComp) or not _synchronous(call.args[0])
        ):
            continue
        name = call.func.id
        keywords = {argument.arg for argument in call.keywords}
        allowed = {"start"} if name == "sum" else {"key", "default"} if name in {"min", "max"} else set()
        if (
            len(keywords) != len(call.keywords) or not keywords <= allowed
            or (len(call.args) != 1 and not (
                name == "sum" and len(call.args) == 2 and not keywords
                and not isinstance(call.args[1], ast.Starred)
            ))
        ):
            continue
        if names is None:
            names = QualifiedNames(
                context.bindings, file.span, assume_static_namespace=_namespace_lookups_only(tree),
            )
        if names.resolve(call.func) == f"builtins.{name}":
            yield _eager_reduction(file, call, call.args[0], name, context.include_proposals)


def _namespace_lookups_only(tree):
    """Allow a direct read through globals() while refusing namespace access in other forms."""
    lookups = {
        node.value.func
        for node in ast.walk(tree)
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load)
        and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
        and node.value.func.id == "globals" and not (node.value.args or node.value.keywords)
    }
    return all(
        node in lookups
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
        and node.id in {"eval", "exec", "globals", "locals", "vars"}
    )


def _eager_reduction(file, call, comprehension, name, propose_generator):
    span = file.span(comprehension)
    conditions = ("builtin", "order", "exceptions")
    assumptions = [
        Assumption("builtin", f"{name} resolves to the standard built-in at runtime."),
        Assumption(
            "order",
            "Interleaving item production with reduction, including user-defined operations, preserves required behavior.",
        ),
        Assumption("exceptions", "The change preserves required exception types, timing and side effects."),
    ]
    risks = [
        Claim(
            "With a generator, later items can be produced after earlier reduction operations.",
            Certainty.INFERRED, ("list", "reducer"),
        ),
        Claim(
            "If StopIteration escapes item production inside the generator it becomes RuntimeError.",
            Certainty.ESTABLISHED, ("list",),
        ),
    ]
    if call.keywords or len(call.args) > 1:
        risks.append(Claim(
            "Later arguments are evaluated before the generator produces items. The list form produces the items first.",
            Certainty.ESTABLISHED, ("list", "reducer"),
        ))
    if name in {"any", "all"}:
        conditions += ("short-circuit",)
        assumptions.append(Assumption(
            "short-circuit", "Skipping later producer calls after the result is known is acceptable.",
        ))
        risks.append(Claim(
            f"{name} can stop on an item and leave later effects or errors unobserved.",
            Certainty.INFERRED, ("list", "reducer"),
        ))
    elif name in {"min", "max"}:
        risks.append(Claim(
            "Comparisons and any key callbacks can run before later items are produced.",
            Certainty.INFERRED, ("list", "reducer"),
        ))
    else:
        risks.append(Claim(
            "Addition can call user-defined code or raise before later items are produced.",
            Certainty.INFERRED, ("list", "reducer"),
        ))
    return Assessment(
        "PCH206",
        Observation(f"{name} receives an eagerly built list comprehension.", span),
        evidence=(
            Evidence("list", "The comprehension stores each produced item in an intermediate list.", span),
            Evidence("reducer", f"This name is lexically unshadowed and refers to built-in {name} in a standard namespace.",
                     file.span(call.func)),
        ),
        assumptions=(*assumptions, Assumption(
            "eager-required", "Item production must finish before reduction starts.",
        )),
        consequences=(Claim(
            "Producing n items stores n references in the intermediate list before the call starts.",
            Certainty.ESTABLISHED, ("list", "reducer"),
        ),),
        alternatives=(
            Alternative(
                "generator", "Pass a generator expression to the reducer.",
                advantages=(Claim(
                    "A generator can avoid the intermediate list storage.",
                    Certainty.INFERRED, ("list",),
                ),),
                disadvantages=(Claim(
                    "Runtime and overall peak memory depend on the workload and require measurement.",
                    Certainty.UNKNOWN,
                ),),
                preconditions=conditions,
                risks=tuple(risks),
                edits=_generator_proposal(file, span) if propose_generator else (),
            ),
            Alternative(
                "eager", "Keep the list comprehension.",
                advantages=(Claim(
                    "If list construction succeeds, all items are ready before the reduction starts.",
                    Certainty.ESTABLISHED, ("list", "reducer"),
                ),),
            ),
        ),
        recommendation=Recommendation(
            "Consider a generator if the change preserves required behavior. Keep eager evaluation when production must finish first.",
            "generator", conditions,
        ),
    )


_LIST_MUTATORS = {"append", "clear", "extend", "insert", "pop", "remove", "reverse", "sort"}
_COLLECTION_MUTATORS = _LIST_MUTATORS | {
    "add", "difference_update", "discard", "intersection_update", "popitem", "setdefault",
    "symmetric_difference_update", "update",
}


def _sequence_change(nodes, calls, matches, methods=_LIST_MUTATORS):
    """Find explicit changes through the observed receiver, including local calls."""
    for node in nodes:
        if isinstance(node, ast.Call) and (invocation := calls.invocation(node)) is not None:
            written = _sequence_writes(invocation[1], matches, methods)
        else:
            written = _sequence_writes((node,), matches, methods)
        if written is not None:
            return written
    return None


def _sequence_writes(nodes, matches, methods):
    for node in nodes:
        if (
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in methods and matches(node.func.value)
        ):
            return node
        if isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name) and matches(node.target):
            return node.target
        for target in _explicit_writes((node,)):
            if isinstance(target, ast.Subscript) and matches(target.value):
                return target
    return None


def _assess_materialization(context: AdvisoryContext) -> Iterator[Assessment]:
    file = context._source
    tree = file._session_tree
    assert tree is not None
    names = None
    calls = _LocalCalls(context, tree)
    for loop in ast.walk(tree):
        if not isinstance(loop, ast.For) or not isinstance(loop.iter, ast.Call):
            continue
        call = loop.iter
        if (
            not isinstance(call.func, ast.Name) or call.func.id not in {"list", "tuple"}
            or call.keywords or len(call.args) != 1 or isinstance(call.args[0], ast.Starred)
        ):
            continue
        name = call.func.id
        if names is None:
            names = QualifiedNames(
                context.bindings, file.span, assume_static_namespace=_namespace_lookups_only(tree),
            )
        if names.resolve(call.func) != f"builtins.{name}":
            continue
        source = call.args[0]
        body = [item for statement in loop.body for item in _body_nodes(statement)]
        details = []
        if isinstance(source, ast.Name):
            binding = calls.references.get(file.span(source))

            if binding is not None:
                def same_source(receiver):
                    return (
                        isinstance(receiver, ast.Name)
                        and calls.references.get(file.span(receiver)) == binding
                    )

                change = _sequence_change(
                    (node for node, _ in body), calls, same_source, _COLLECTION_MUTATORS,
                )
                if change is not None:
                    details.append(Evidence(
                        "source-change", "This operation can change state through the input binding.",
                        file.span(change),
                    ))
        if (
            isinstance(source, ast.Call) and isinstance(source.func, ast.Attribute)
            and source.func.attr in {"items", "keys", "values"} and not (source.args or source.keywords)
            and any(isinstance(node, ast.Call) for node, _ in body)
        ):
            details.append(Evidence(
                "possible-view", f"The input comes from a {source.func.attr}() call that can supply a live view.",
                file.span(source),
            ))
        early = next((
            node for node, nested in body
            if isinstance(node, (ast.Return, ast.Raise)) or isinstance(node, ast.Break) and not nested
        ), None)
        if early is not None:
            details.append(Evidence(
                "early-exit", "This site can end iteration before every input item is consumed.",
                file.span(early),
            ))
        yield _iteration_materialization(file, loop, call, name, details)


def _iteration_materialization(file, loop, call, name, details):
    conditions = ("builtin", "snapshot", "order", "full-evaluation")
    risk = Claim(
        "Direct iteration can interleave input work, exceptions and loop effects. "
        "An early exit can leave input items unevaluated, and changes to a live container can affect or interrupt traversal.",
        Certainty.INFERRED, ("conversion", "loop"),
    )
    keep = any(item.id in {"source-change", "possible-view"} for item in details)
    return Assessment(
        "PCH207",
        Observation(f"This loop iterates over an explicit {name} conversion.", file.span(call)),
        evidence=(
            Evidence("conversion", f"The iterable is passed to built-in {name} in a standard namespace.",
                     file.span(call)),
            Evidence("loop", "The loop consumes the result of the conversion directly.", file.span(loop)),
            *details,
        ),
        assumptions=(
            Assumption("builtin", f"{name} resolves to the standard built-in at runtime."),
            Assumption("snapshot", "The loop can use a live input iterator without requiring a snapshot."),
            Assumption("order", "Interleaving iteration with loop work preserves effects and exceptions."),
            Assumption("full-evaluation", "Finishing input evaluation before the first loop iteration is optional."),
            Assumption("snapshot-needed", "Iteration needs the original entries even if the underlying input changes."),
        ),
        consequences=(Claim(
            f"With built-in {name}, conversion finishes before the loop body runs.",
            Certainty.INFERRED, ("conversion", "loop"), ("builtin",),
        ),),
        alternatives=(
            Alternative(
                "direct", "Iterate over the input expression directly.",
                advantages=(Claim(
                    "If conversion creates a new collection, direct iteration can avoid its allocation and item references.",
                    Certainty.INFERRED, ("conversion",),
                ),),
                disadvantages=(Claim(
                    "The effect on runtime and peak memory depends on the workload.",
                    Certainty.UNKNOWN,
                ),),
                preconditions=conditions,
                risks=(risk,),
            ),
            Alternative(
                "snapshot", "Keep the eager conversion.",
                advantages=(Claim(
                    "A shallow snapshot keeps the original item references in order if the input later changes membership.",
                    Certainty.INFERRED, ("conversion", "loop"), ("builtin",),
                ),),
            ),
        ),
        recommendation=(
            Recommendation("Keep the conversion if the loop can change the underlying input and requires its original entries.",
                           "snapshot", ("snapshot-needed",))
            if keep else Recommendation(
                "Consider direct iteration when a snapshot and eager evaluation are unnecessary.",
                "direct", conditions,
            )
        ),
    )


def _sequence_source(value, file, reaching, assignments):
    """Follow uniquely reaching local copies to an explicit sequence expression."""
    seen = set()
    while isinstance(value, ast.Name):
        fact = reaching.get(file.span(value))
        if fact is None or fact.status != "bound" or len(fact.definitions) != 1:
            return None
        definition, = fact.definitions
        if definition in seen:
            return None
        seen.add(definition)
        value = assignments.get(definition)
    return value if isinstance(value, (ast.List, ast.Tuple, ast.ListComp)) else None


def _known_unhashable(value):
    return (
        isinstance(value, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp))
        or isinstance(value, ast.Tuple) and any(_known_unhashable(item) for item in value.elts)
    )


def _assess_membership(context: AdvisoryContext) -> Iterator[Assessment]:
    file = context._source
    tree = file._session_tree
    assert tree is not None
    nodes = tuple(ast.walk(tree))
    calls = _LocalCalls(context, tree)
    assignments = None
    seen = set()
    for loop in reversed(nodes):
        if isinstance(loop, (ast.For, ast.AsyncFor)):
            if isinstance(loop.iter, (ast.List, ast.Tuple)) and (
                len(loop.iter.elts) < 2 and not any(isinstance(item, ast.Starred) for item in loop.iter.elts)
            ):
                continue
            repeated = ()
        elif isinstance(loop, ast.While):
            if isinstance(loop.test, ast.Constant) and not loop.test.value:
                continue
            repeated = (loop.test,)
        else:
            continue
        body = tuple(node for statement in (*repeated, *loop.body)
                     for node, _ in _body_nodes(statement))
        for compare in body:
            if (
                not isinstance(compare, ast.Compare) or compare in seen or len(compare.ops) != 1
                or not isinstance(compare.ops[0], (ast.In, ast.NotIn))
            ):
                continue
            receiver = compare.comparators[0]
            change = None
            if isinstance(receiver, ast.Name):
                if assignments is None:
                    assignments = {
                        file.span(node.targets[0]): node.value for node in nodes
                        if isinstance(node, ast.Assign) and len(node.targets) == 1
                        and isinstance(node.targets[0], ast.Name)
                    }
                sequence = _sequence_source(receiver, file, calls.reaching, assignments)
                if sequence is None or file.span(sequence).start >= file.span(loop).start:
                    continue
                if not isinstance(sequence, ast.Tuple):

                    def same_sequence(value):
                        return (
                            isinstance(value, ast.Name)
                            and _sequence_source(value, file, calls.reaching, assignments) is sequence
                        )

                    change = _sequence_change(body, calls, same_sequence)
            elif (
                isinstance(receiver, (ast.List, ast.Tuple)) and len(receiver.elts) >= 4
                and all(isinstance(item, ast.Constant) for item in receiver.elts)
            ):
                sequence = receiver
            else:
                continue
            if isinstance(sequence, (ast.List, ast.Tuple)) and len(sequence.elts) < 2:
                if change is None and not any(isinstance(item, ast.Starred) for item in sequence.elts):
                    continue
            seen.add(compare)
            yield _membership_scans(file, loop, compare, sequence, change)


def _membership_scans(file, loop, compare, sequence, change):
    conditions = ("keys", "semantics", "stable", "reuse")
    items = sequence.elts if isinstance(sequence, (ast.List, ast.Tuple)) else ()
    unhashable = next(
        (item for item in (compare.left, *items) if _known_unhashable(item)), None,
    )
    details = []
    if change is not None:
        details.append(Evidence(
            "sequence-change", "An operation can change the sequence during the loop.", file.span(change),
        ))
    if unhashable is not None:
        details.append(Evidence(
            "unhashable-value", "This expression produces an unhashable value if evaluated successfully.",
            file.span(unhashable),
        ))
    return Assessment(
        "PCH208",
        Observation("The loop can repeat a membership check against a list or tuple.", file.span(compare)),
        evidence=(
            Evidence("sequence", "This expression supplies the membership sequence.", file.span(sequence)),
            Evidence("probe", "The loop contains this membership test.", file.span(compare)),
            Evidence("loop", "The membership test is in this loop condition or body.", file.span(loop)),
            *details,
        ),
        assumptions=(
            Assumption("keys", "Every element and probe is hashable and hashes stay consistent with equality."),
            Assumption("semantics", "Hashing, comparison order and counts, duplicate handling and exceptions may change "
                       "without affecting required behavior."),
            Assumption("stable", "The index stays consistent with the current sequence contents."),
            Assumption("reuse", "The index can be built once and reused across enough probes to justify construction."),
            Assumption("sequence-needed", "Comparisons or changing or unhashable values need sequence membership."),
        ),
        consequences=(Claim(
            "Sequence membership scans in order. With stable contents, a miss can inspect all n elements.",
            Certainty.ESTABLISHED, ("sequence", "probe"),
        ),),
        alternatives=(
            Alternative(
                "index", "Build a set once for membership and keep the sequence for any ordered uses.",
                advantages=(Claim(
                    "With well-distributed hashes and bounded hash and equality costs, a reused set usually takes "
                    "constant time per probe instead of scanning the sequence.",
                    Certainty.INFERRED, ("sequence", "probe", "loop"), conditions,
                ),),
                disadvantages=(
                    Claim(
                        "Index construction processes the items up front and retains an entry per distinct key.",
                        Certainty.INFERRED, ("sequence",), ("keys",),
                    ),
                    Claim("The runtime and memory trade-off on this workload is unmeasured.", Certainty.UNKNOWN),
                ),
                preconditions=conditions,
                risks=(Claim(
                    "A set can reject unhashable values, call different comparison methods, or become stale when its source changes.",
                    Certainty.INFERRED, ("sequence", "probe"),
                ),),
            ),
            Alternative(
                "sequence", "Keep sequence membership.",
                advantages=(Claim(
                    "A sequence can test unhashable values and avoids building another collection.",
                    Certainty.INFERRED, ("sequence", "probe"),
                ),),
            ),
        ),
        recommendation=(
            Recommendation("Keep sequence membership when a set cannot represent the values or would go stale.",
                           "sequence", ("sequence-needed",))
            if details else Recommendation(
                "Consider a reusable membership set if it preserves semantics and amortizes construction.",
                "index", conditions,
            )
        ),
    )


BUILTIN_ADVISORIES = (
    Advisory("PCH201", _assess, requires=frozenset({"tree", "bindings", "binding_availability"})),
    Advisory("PCH206", _assess_reductions, requires=frozenset({"tree", "bindings"})),
    Advisory("PCH207", _assess_materialization, requires=frozenset({"tree", "bindings", "binding_availability"})),
    Advisory("PCH208", _assess_membership, requires=frozenset({"tree", "bindings", "binding_availability"})),
)
