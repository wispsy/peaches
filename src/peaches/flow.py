"""Conservative reaching definitions for function-local Python reads."""

import ast
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from parse_py3 import Span

from .bindings import BindingIndex, Declaration, LocatedNode, Reference

Availability = Literal["bound", "possibly-bound", "unbound", "unresolved", "indeterminate"]
State = dict[str, frozenset[Span | None]]
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_DYNAMIC = {"eval", "exec", "locals", "globals", "vars"}
_UNBOUND = frozenset({None})


@dataclass(frozen=True)
class BindingAvailability:
    reference: Reference
    status: Availability
    definitions: tuple[Span, ...] = ()


@dataclass
class _LoopTransfers:
    breaks: State | None = None
    continues: State | None = None


def _join(*states: State | None) -> State | None:
    live = [state for state in states if state is not None]
    if not live:
        return None
    result = {}
    for name in live[0]:
        reaching = [state[name] for state in live]
        result[name] = frozenset().union(*reaching) if all(reaching) else frozenset()
    return result


class _FunctionFlow:
    def __init__(
        self, references: dict[Span, Reference], declarations: tuple[Declaration, ...],
        span: Callable[[LocatedNode], Span], facts: dict[Span, BindingAvailability],
    ):
        self.references = references
        self.declarations = declarations
        self.span = span
        self.facts = facts

    def read(self, node: ast.AST, state: State) -> None:
        if isinstance(node, ast.Name) and (ref := self.references.get(self.span(node))):
            reaching = state[ref.name]
            if not reaching:
                status: Availability = "indeterminate"
            elif reaching == _UNBOUND:
                status = "unbound"
            elif None in reaching:
                status = "possibly-bound"
            else:
                status = "bound"
            definitions = tuple(sorted(
                (site for site in reaching if site is not None), key=lambda site: site.start
            ))
            self.facts[ref.span] = BindingAvailability(ref, status, definitions)
        for child in ast.iter_child_nodes(node):
            self.read(child, state)

    def writes(self, node: LocatedNode) -> tuple[Declaration, ...]:
        region = self.span(node)
        return tuple(
            site for site in self.declarations
            if region.start <= site.span.start and site.span.end <= region.end
            and site.kind != "parameter"
        )

    def possible_writes(self, node: LocatedNode, state: State) -> State:
        merged = state.copy()
        for site in self.writes(node):
            if merged[site.name]:
                definition = None if site.kind in ("deletion", "exception") else site.span
                merged[site.name] |= {definition}
        return merged

    def apply(self, sites: tuple[Declaration, ...], state: State) -> State:
        result = state.copy()
        for site in sites:
            if site.kind == "annotation" and not site.simple_assignment:
                continue
            result[site.name] = _UNBOUND if site.kind == "deletion" else frozenset({site.span})
        return result

    def assign_target(self, target: ast.expr, state: State) -> State:
        # Unpacking stores targets from left to right. Receivers and indices
        # can read names assigned by earlier elements of the same target.
        if isinstance(target, (ast.Tuple, ast.List)):
            for element in target.elts:
                state = self.assign_target(element, state)
        elif isinstance(target, ast.Starred):
            state = self.assign_target(target.value, state)
        elif isinstance(target, ast.Name):
            state = self.apply(self.writes(target), state)
        else:
            self.read(target, state)
        return state

    def block(
        self, statements: list[ast.stmt], state: State, transfers: _LoopTransfers | None = None,
    ) -> State | None:
        for node in statements:
            state = self.statement(node, state, transfers)
            if state is None:
                break
        return state

    def loop(
        self, node: ast.For | ast.AsyncFor | ast.While, state: State, outer: _LoopTransfers | None,
    ) -> State | None:
        conditional = isinstance(node, ast.While)
        if not conditional:
            self.read(node.iter, state)

        head = state
        while True:
            transfers = _LoopTransfers()
            if conditional:
                body_entry, exhausted = self.condition(node.test, head)
            else:
                body_entry = self.assign_target(node.target, head)
                exhausted = head
            body_exit = self.block(node.body, body_entry, transfers)
            next_head = _join(state, body_exit, transfers.continues)
            if next_head == head:
                break
            head = next_head
        # Transfers from an inner loop's else suite belong to the enclosing loop.
        return _join(self.block(node.orelse, exhausted, outer), transfers.breaks)

    def pattern_paths(self, pattern: ast.pattern, state: State) -> tuple[State, State | None]:
        if isinstance(pattern, ast.MatchAs):
            if pattern.pattern is None:
                return self.apply(self.writes(pattern), state), None
            matched, failure = self.pattern_paths(pattern.pattern, state)
            aliases = tuple(site for site in self.writes(pattern) if site.span == self.span(pattern))
            return self.apply(aliases, matched), failure
        if isinstance(pattern, ast.MatchOr):
            successes = []
            remaining = state
            for alternative in pattern.patterns:
                matched, remaining = self.pattern_paths(alternative, remaining)
                successes.append(matched)
                if remaining is None:
                    break
            merged = _join(*successes)
            assert merged is not None
            return merged, remaining
        if isinstance(pattern, (ast.MatchSequence, ast.MatchMapping, ast.MatchClass)):
            matched = state
            for item in ast.iter_child_nodes(pattern):
                if isinstance(item, ast.pattern):
                    matched, _ = self.pattern_paths(item, matched)
            if isinstance(pattern, ast.MatchMapping) and pattern.rest is not None:
                captures = tuple(
                    site for site in self.writes(pattern) if site.span == self.span(pattern)
                )
                matched = self.apply(captures, matched)
            # Python leaves partial captures on failed destructuring unspecified.
            return matched, self.possible_writes(pattern, state)
        matched = self.apply(self.writes(pattern), state)
        return matched, None if isinstance(pattern, ast.MatchStar) else state

    def match_statement(
        self, node: ast.Match, state: State, transfers: _LoopTransfers | None,
    ) -> State | None:
        self.read(node.subject, state)
        exits = []
        unmatched = state
        for case in node.cases:
            # Dotted values, mapping keys, and class expressions can read locals.
            # Include any partial captures that Python permits within the pattern.
            self.read(case.pattern, self.possible_writes(case.pattern, unmatched))
            matched, failure = self.pattern_paths(case.pattern, unmatched)
            if case.guard is not None:
                matched, rejected = self.condition(case.guard, matched)
                # A false guard can leave captures and assignments visible later.
                failure = _join(failure, rejected)
            exits.append(self.block(case.body, matched, transfers))
            if failure is None:
                return _join(*exits)
            unmatched = failure
        return _join(unmatched, *exits)

    def try_statement(
        self, node: ast.Try | ast.TryStar, state: State, outer: _LoopTransfers | None,
    ) -> State | None:
        pending = _LoopTransfers()
        during = state
        for statement in node.body:
            during = self.possible_writes(statement, during)
        group = isinstance(node, ast.TryStar)
        normal = self.block(node.body, state, pending)
        if normal is not None:
            normal = self.block(node.orelse, normal, pending)
        exits = [normal]
        for handler in node.handlers:
            if handler.type:
                self.read(handler.type, during)
            handled = during.copy()
            exception = handler.name
            if exception in handled:
                handled[exception] = frozenset({self.span(handler)})
            handler_transfers = _LoopTransfers()
            completed = self.block(handler.body, handled, handler_transfers)
            partial = None
            if group:
                # Later clauses can handle remaining subgroups even if this
                # handler raises. Any writes made before that raise still reach them.
                partial = handled
                for statement in handler.body:
                    partial = self.possible_writes(statement, partial)
                    if isinstance(statement, ast.Raise):
                        break
            for outgoing in (completed, partial, handler_transfers.breaks, handler_transfers.continues):
                if outgoing is not None and exception in outgoing:
                    outgoing[exception] = _UNBOUND
            pending.breaks = _join(pending.breaks, handler_transfers.breaks)
            pending.continues = _join(pending.continues, handler_transfers.continues)
            exits.append(completed)
            if group:
                during = _join(during, completed, partial)
        live = _join(*exits)
        if node.finalbody:
            # Exceptions and returns also enter finally. Widen reads across those
            # inputs, then replay each ordinary edge to retain its destination.
            exceptional = self.possible_writes(node, state)
            joined = _join(exceptional, live, pending.breaks, pending.continues)
            self.block(node.finalbody, joined)
            effects = _FunctionFlow(self.references, self.declarations, self.span, {})
            effects.block(node.finalbody, exceptional, outer)
            live, pending.breaks, pending.continues = (
                effects.block(node.finalbody, incoming, outer) if incoming is not None else None
                for incoming in (live, pending.breaks, pending.continues)
            )
        if outer is not None:
            outer.breaks = _join(outer.breaks, pending.breaks)
            outer.continues = _join(outer.continues, pending.continues)
        return live

    def with_statement(
        self, node: ast.With | ast.AsyncWith, state: State, transfers: _LoopTransfers | None,
    ) -> State | None:
        suppressed = None
        for index, item in enumerate(node.items):
            self.read(item.context_expr, state)
            if index:
                # Earlier managers can suppress a failure while entering this one.
                suppressed = _join(suppressed, state)
            target = item.optional_vars
            if target is not None:
                if not isinstance(target, ast.Name):
                    # __exit__ also sees failures during unpacking or a target store.
                    suppressed = _join(suppressed, self.possible_writes(target, state))
                state = self.assign_target(target, state)
        normal = self.block(node.body, state, transfers)
        for statement in node.body:
            if isinstance(statement, (ast.Break, ast.Continue)):
                break
            if isinstance(statement, ast.Return) and statement.value is None:
                break
            state = self.possible_writes(statement, state)
            if not isinstance(statement, (ast.Pass, ast.Global, ast.Nonlocal)):
                suppressed = _join(suppressed, state)
            if isinstance(statement, (ast.Return, ast.Raise)):
                break
        return _join(normal, suppressed)

    def condition(self, node: ast.expr, state: State) -> tuple[State, State]:
        if isinstance(node, ast.NamedExpr):
            truthy, falsy = self.condition(node.value, state)
            # A short-circuit value may have its truth tested again after assignment.
            assigned = self.apply(self.writes(node.target), _join(truthy, falsy))
            return assigned, assigned
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            truthy, falsy = self.condition(node.operand, state)
            return falsy, truthy
        if isinstance(node, ast.BoolOp):
            bypassed = []
            conjunction = isinstance(node.op, ast.And)
            for value in node.values[:-1]:
                truthy, falsy = self.condition(value, state)
                state, bypass = (truthy, falsy) if conjunction else (falsy, truthy)
                bypassed.append(bypass)
            truthy, falsy = self.condition(node.values[-1], state)
            if conjunction:
                falsy = _join(falsy, *bypassed)
            else:
                truthy = _join(truthy, *bypassed)
            return truthy, falsy
        if any(isinstance(item, ast.NamedExpr) for item in ast.walk(node)):
            state = {name: frozenset() for name in state}
        self.read(node, state)
        return state, state

    def statement(
        self, node: ast.stmt, state: State, transfers: _LoopTransfers | None,
    ) -> State | None:
        if isinstance(node, ast.If):
            truthy, falsy = self.condition(node.test, state)
            return _join(
                self.block(node.body, truthy, transfers),
                self.block(node.orelse, falsy, transfers),
            )
        if isinstance(node, ast.While):
            return self.loop(node, state, transfers)
        if isinstance(node, ast.Match) and not any(
            isinstance(item, ast.NamedExpr) for item in ast.walk(node.subject)
        ):
            return self.match_statement(node, state, transfers)
        if any(isinstance(item, ast.NamedExpr) for item in ast.walk(node)):
            unknown = {name: frozenset() for name in state}
            self.read(node, unknown)
            return unknown
        if isinstance(node, (ast.For, ast.AsyncFor)):
            return self.loop(node, state, transfers)
        if isinstance(node, (ast.Try, ast.TryStar)):
            return self.try_statement(node, state, transfers)
        if isinstance(node, (ast.With, ast.AsyncWith)):
            return self.with_statement(node, state, transfers)
        self.read(node, state)
        if isinstance(node, ast.Break):
            if transfers is not None:
                transfers.breaks = _join(transfers.breaks, state)
            return None
        if isinstance(node, ast.Continue):
            if transfers is not None:
                transfers.continues = _join(transfers.continues, state)
            return None
        if isinstance(node, (ast.Return, ast.Raise)):
            return None
        return self.apply(self.writes(node), state)


def index_binding_availability(
    tree: ast.Module, span: Callable[[LocatedNode], Span], index: BindingIndex,
) -> tuple[BindingAvailability, ...]:
    facts: dict[Span, BindingAvailability] = {}
    functions = {scope.span: scope.id for scope in index.scopes if scope.kind == "function"}
    declarations: dict[int, list[Declaration]] = {}
    for binding in index.bindings:
        declarations.setdefault(binding.scope, []).extend(binding.declarations)
    references: dict[int, dict[Span, Reference]] = {}
    dynamic_scopes = set()
    for read in index.references:
        if read.name in _DYNAMIC:
            dynamic_scopes.add(read.scope)
        if read.owner == read.scope:
            references.setdefault(read.scope, {})[read.span] = read
    for node in ast.walk(tree):
        if not isinstance(node, _FUNCTIONS) or (scope := functions.get(span(node))) is None:
            continue
        sites = tuple(site for site in declarations.get(scope, ()) if site.scope == scope)
        local_reads = {
            location: read for location, read in references.get(scope, {}).items()
            if any(site.name == read.name for site in sites)
        }
        if scope in dynamic_scopes:
            facts.update((loc, BindingAvailability(read, "indeterminate")) for loc, read in local_reads.items())
            continue
        initial = {site.name: _UNBOUND for site in sites}
        initial.update(
            (site.name, frozenset({site.span})) for site in sites if site.kind == "parameter"
        )
        _FunctionFlow(local_reads, sites, span, facts).block(node.body, initial)
    return tuple(facts.get(ref.span, BindingAvailability(ref, "unresolved")) for ref in index.references)
