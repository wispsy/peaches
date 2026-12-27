import ast
import symtable
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from peaches import Rule, RuleError, lint
from peaches.analysis import analyse_source


class BindingTests(unittest.TestCase):
    def test_mapping_and_class_patterns_keep_captures_and_loop_transfers(self):
        raw = """\
def choose(values, kind, keys):
    for value in values:
        match value:
            case {keys.name: kind(item, flagged=True), **rest} if item:
                found = item, rest
                break
            case _:
                continue
    else:
        found = None
    return found
"""
        context = analyse_source(Path("structured.py"), raw.encode(), None)
        facts = {
            (fact.reference.span.start.line, fact.reference.name): fact
            for fact in context.binding_availability
        }
        for line, name in ((4, "keys"), (4, "kind"), (4, "item"), (5, "item"), (5, "rest")):
            self.assertEqual(facts[line, name].status, "bound")
        self.assertEqual(facts[11, "found"].status, "bound")
        self.assertEqual(len(facts[11, "found"].definitions), 2)
        namespace = {}
        exec(compile(raw, "structured.py", "exec"), namespace)

        class Entry:
            __match_args__ = ("value",)

            def __init__(self, value, flagged):
                self.value, self.flagged = value, flagged

        class Keys:
            name = "test"

        choose = namespace["choose"]
        entries = [{"test": Entry(1, False)}, {"test": Entry(2, True), "other": 3}]
        self.assertEqual(choose(entries, Entry, Keys), (2, {"other": 3}))
        self.assertIsNone(choose(entries[:1], Entry, Keys))

    def test_or_patterns_join_alternative_definitions_inside_a_sequence(self):
        raw = """\
def choose(value, flag):
    match value:
        case [(0, item) | (item, 1)] as whole if flag:
            return item, whole
        case _:
            return item

def always(value):
    match value:
        case (0 as item) | item:
            pass
    return item
"""
        context = analyse_source(Path("alternatives.py"), raw.encode(), None)
        facts = {
            (fact.reference.span.start.line, fact.reference.name): fact
            for fact in context.binding_availability
        }
        self.assertEqual(facts[4, "item"].status, "bound")
        self.assertEqual(len(facts[4, "item"].definitions), 2)
        self.assertEqual(facts[4, "whole"].status, "bound")
        self.assertEqual(facts[6, "item"].status, "possibly-bound")
        self.assertEqual(facts[12, "item"].status, "bound")
        self.assertEqual(len(facts[12, "item"].definitions), 2)
        namespace = {}
        exec(compile(raw, "alternatives.py", "exec"), namespace)
        choose = namespace["choose"]
        self.assertEqual(choose([(0, 7)], True), (7, [(0, 7)]))
        self.assertEqual(choose([(7, 1)], True), (7, [(7, 1)]))
        self.assertEqual(choose([(7, 1)], False), 7)
        with self.assertRaises(UnboundLocalError):
            choose([(7, 2)], False)
        self.assertEqual(namespace["always"](0), 0)
        self.assertEqual(namespace["always"](8), 8)

    def test_nested_sequence_captures_and_failure(self):
        raw = """\
def choose(value, flag):
    match value:
        case ([first, 1], *tail) as whole if first and flag:
            return first, tail, whole
        case _:
            return first
"""
        context = analyse_source(Path("sequences.py"), raw.encode(), None)
        facts = {
            (fact.reference.span.start.line, fact.reference.name): fact
            for fact in context.binding_availability
        }
        for name in ("first", "tail", "whole"):
            self.assertEqual(facts[4, name].status, "bound")
            self.assertEqual(len(facts[4, name].definitions), 1)
        self.assertEqual(facts[3, "first"].status, "bound")
        self.assertEqual(facts[6, "first"].status, "possibly-bound")
        namespace = {}
        exec(compile(raw, "sequences.py", "exec"), namespace)
        choose = namespace["choose"]
        self.assertEqual(choose(([7, 1], 2, 3), True), (7, [2, 3], ([7, 1], 2, 3)))
        self.assertEqual(choose(([7, 1], 2), False), 7)
        with self.assertRaises(UnboundLocalError):
            choose(([7, 0], 2), True)

    def test_literal_and_capture_match_paths(self):
        raw = """\
def choose(value, flag):
    match value:
        case 1 as item if item and flag:
            result = item
        case _:
            result = 2
    return item, result

def loop(values):
    for value in values:
        match value:
            case None:
                continue
            case item:
                found = item
                break
    else:
        found = 0
    return found
"""
        context = analyse_source(Path("matches.py"), raw.encode(), None)
        facts = {
            (fact.reference.span.start.line, fact.reference.name): fact
            for fact in context.binding_availability
        }
        self.assertEqual(facts[3, "item"].status, "bound")
        self.assertEqual(facts[4, "item"].status, "bound")
        self.assertEqual(facts[7, "item"].status, "possibly-bound")
        self.assertEqual(facts[7, "result"].status, "bound")
        self.assertEqual(facts[15, "item"].status, "bound")
        self.assertEqual(facts[19, "found"].status, "bound")
        self.assertEqual(len(facts[19, "found"].definitions), 2)
        namespace = {}
        exec(compile(raw, "matches.py", "exec"), namespace)
        self.assertEqual(namespace["choose"](1, True), (1, 1))
        self.assertEqual(namespace["choose"](1, False), (1, 2))
        with self.assertRaises(UnboundLocalError):
            namespace["choose"](2, False)
        self.assertEqual(namespace["loop"]([None, 5]), 5)
        self.assertEqual(namespace["loop"]([None]), 0)

    def test_flow_distinguishes_reaching_definitions_from_lexical_scope(self):
        source = """\
def choose(flag, values):
    print(later)  # before
    if flag:
        later = 1
    print(later)  # conditional
    if flag:
        merged = 1
    else:
        merged = 2
    print(merged)  # merged
    for value in values:
        print(value)  # target
        loop = value
    print(loop)  # zero
    del merged
    print(merged)  # deleted
    if flag:
        return
    surviving = 3
    print(surviving)  # surviving
    try:
        maybe = 4
        call()
    except ValueError as caught:
        print(caught)  # handler
    finally:
        print(maybe)  # cleanup
    print(caught)  # expired

def dynamic():
    value = 1
    print(locals())
    print(value)  # dynamic
"""
        context = analyse_source(Path("flow.py"), source.encode(), None)
        lines = source.splitlines()
        marked = {
            line.split("  # ", 1)[1]: fact
            for fact in context.binding_availability
            if fact.reference.name != "print"
            and "  # " in (line := lines[fact.reference.span.start.line - 1])
        }
        expected = {
            "before": "unbound", "conditional": "possibly-bound", "merged": "bound",
            "target": "bound", "zero": "possibly-bound", "deleted": "unbound",
            "surviving": "bound", "handler": "bound", "cleanup": "possibly-bound",
            "expired": "unbound", "dynamic": "indeterminate",
        }
        self.assertEqual({label: fact.status for label, fact in marked.items()}, expected)
        self.assertEqual(len(marked["merged"].definitions), 2)
        self.assertEqual(len(marked["before"].definitions), 0)
        symbols = next(
            child for child in symtable.symtable(source, "flow.py", "exec").get_children()
            if child.get_name() == "choose"
        )
        self.assertTrue(all(symbols.lookup(name).is_local() for name in ("later", "merged", "caught")))

    def test_reaching_definitions_agree_with_cpython_on_selected_paths(self):
        source = """\
def qualified(flag):
    if flag:
        value = 42
    return value

def filtered(flag):
    if flag:
        return None
    item = 17
    return item
"""
        context = analyse_source(Path("branches.py"), source.encode(), None)
        facts = {fact.reference.name: fact.status for fact in context.binding_availability}
        namespace = {}
        exec(compile(source, "branches.py", "exec"), namespace)
        self.assertEqual(namespace["qualified"](True), 42)
        with self.assertRaises(UnboundLocalError):
            namespace["qualified"](False)
        self.assertEqual(facts["value"], "possibly-bound")
        self.assertEqual(namespace["filtered"](False), 17)
        self.assertEqual(facts["item"], "bound")

    def test_loop_back_edges_and_else_reach_the_expected_reads(self):
        source = """\
def loop(sequence):
    value = 1
    for element in sequence:
        seen = value
        if element:
            value = 2
        else:
            return seen
    else:
        value = 3
    return value

def with_break(sequence):
    for element in sequence:
        if element:
            break
    else:
        result = 5
    return result

async def asynchronous(sequence):
    async for element in sequence:
        value = element
    else:
        value = 7
    return value

def conditional(flag):
    count = 1
    while count and flag:
        count = 0
    else:
        count = 8
    return count
"""
        context = analyse_source(Path("loops.py"), source.encode(), None)
        facts = {
            (fact.reference.name, fact.reference.span.start.line): fact
            for fact in context.binding_availability
        }

        def reaching(name, line):
            fact = facts[name, line]
            return fact.status, [span.start.line for span in fact.definitions]

        self.assertEqual(reaching("value", 4), ("bound", [2, 6]))
        self.assertEqual(reaching("value", 11), ("bound", [10]))
        self.assertEqual(reaching("result", 19), ("possibly-bound", [18]))
        self.assertEqual(reaching("value", 26), ("bound", [25]))
        self.assertEqual(reaching("count", 30), ("bound", [29, 31]))
        self.assertEqual(reaching("count", 34), ("bound", [33]))

        namespace = {}
        exec(compile(source, "loops.py", "exec"), namespace)
        self.assertEqual(namespace["loop"]([]), 3)
        self.assertEqual(namespace["loop"]([False]), 1)
        self.assertEqual(namespace["loop"]([True, False]), 2)
        self.assertEqual(namespace["conditional"](True), 8)
        with self.assertRaises(UnboundLocalError):
            namespace["with_break"]([True])

    def test_break_bypasses_else_and_continue_reaches_the_next_iteration(self):
        source = """\
def transfer(actions):
    value = 1  # initial
    for action in actions:
        seen = value  # iteration
        if action == "break":
            value = 2  # broken
            break
        if action == "continue":
            value = 3  # continued
            continue
        value = 4  # normal
    else:
        observed = value  # completion
        value = 5  # else
    return value  # exit

def retry(flags):
    pending = True  # pending
    while pending:  # condition
        if flags.pop():
            pending = False  # stopped
            continue
        else:
            break
    return pending
"""
        facts = self._labeled_flow(source)
        self.assertEqual(facts["iteration"], ("bound", {"initial", "continued", "normal"}))
        self.assertEqual(facts["completion"], ("bound", {"initial", "continued", "normal"}))
        self.assertEqual(facts["exit"], ("bound", {"broken", "else"}))
        self.assertEqual(facts["condition"], ("bound", {"stopped", "pending"}))

        namespace = {}
        exec(compile(source, "loop_transfers.py", "exec"), namespace)
        self.assertEqual(namespace["transfer"](["continue", "normal"]), 5)
        self.assertEqual(namespace["transfer"](["normal", "break"]), 2)
        self.assertTrue(namespace["retry"]([False]))
        self.assertFalse(namespace["retry"]([True]))

    def test_nested_loop_else_transfers_to_the_enclosing_loop(self):
        source = """\
def nested(groups):
    value = 1  # initial
    for group in groups:
        seen = value  # iteration
        for item in group:
            if item:
                break
        else:
            value = 2  # empty
            continue
        value = 3  # found
        break
    else:
        value = 4  # exhausted
    return value  # exit
"""
        facts = self._labeled_flow(source)
        self.assertEqual(facts["iteration"], ("bound", {"initial", "empty"}))
        self.assertEqual(facts["exit"], ("bound", {"found", "exhausted"}))
        namespace = {}
        exec(compile(source, "nested_loops.py", "exec"), namespace)
        self.assertEqual(namespace["nested"]([[], [False], []]), 4)
        self.assertEqual(namespace["nested"]([[], [False, True], []]), 3)

    def test_loop_unpacking_targets_read_in_store_order(self):
        source = """\
def unpack(rows, box, slots):
    for (
        first,  # first-definition
        slots[first],  # index-read
        [receiver, *tail],  # unpack-definition
        receiver.value,  # receiver-read
        slots[later],  # premature-read
        later,  # later-definition
    ) in rows:
        return tail  # body-read
    return first  # empty-read
"""
        context = analyse_source(Path("targets.py"), source.encode(), None)
        lines = source.splitlines()
        def label(line):
            return lines[line - 1].partition("#")[2].strip()
        facts = {
            (fact.reference.name, label(fact.reference.span.start.line)): (
                fact.status, {label(site.start.line) for site in fact.definitions}
            )
            for fact in context.binding_availability
        }
        self.assertEqual(facts["first", "index-read"], ("bound", {"first-definition"}))
        self.assertEqual(facts["receiver", "receiver-read"], ("bound", {"unpack-definition"}))
        self.assertEqual(facts["later", "premature-read"], ("unbound", set()))
        self.assertEqual(facts["tail", "body-read"], ("bound", {"unpack-definition"}))
        self.assertEqual(facts["first", "empty-read"], ("unbound", set()))
        namespace = {}
        exec(compile(source, "targets.py", "exec"), namespace)
        receiver = type("Receiver", (), {})()
        slots = {}
        with self.assertRaises(UnboundLocalError):
            namespace["unpack"]([(0, 1, [receiver, 2], 3, 4, 5)], None, slots)
        self.assertEqual(slots, {0: 1})
        self.assertEqual(receiver.value, 3)

    def test_context_managers_evaluate_items_before_body_and_may_suppress(self):
        source = """\
def use(first, observe):
    old = 1  # original
    with first as chosen, chosen as selected:  # enters-in-order
        observe(selected)  # body-entry
        old = 2  # body-write
        result = selected
    observe(old)  # after-context
    return result  # maybe-result
"""
        facts = self._labeled_flow(source)
        self.assertEqual(facts["enters-in-order"], ("bound", {"enters-in-order"}))
        self.assertEqual(facts["body-entry"], ("bound", {"enters-in-order"}))
        self.assertEqual(facts["after-context"], ("bound", {"body-write", "original"}))
        self.assertEqual(facts["maybe-result"], ("possibly-bound", {""}))

        from contextlib import contextmanager

        @contextmanager
        def outer(manager):
            try:
                yield manager
            except ValueError:
                pass

        @contextmanager
        def failing():
            raise ValueError
            yield

        values = []
        namespace = {}
        exec(compile(source, "context_flow.py", "exec"), namespace)
        with self.assertRaises(UnboundLocalError):
            namespace["use"](outer(failing()), values.append)
        self.assertEqual(values, [1])

    def test_async_context_manager_preserves_direct_loop_transfer(self):
        source = """\
async def select(managers, observe):
    result = 0  # initial
    for manager in managers:
        async with manager as value:
            observe(value)  # async-body
            break
        result = 1  # unreachable
    else:
        result = 2  # empty
    return result  # after-loop
"""
        # The observation may raise and be suppressed. With a direct break
        # and no earlier raising operations, only the empty path takes else.
        direct = source.replace("            observe(value)  # async-body\n", "")
        self.assertEqual(self._labeled_flow(source)["async-body"][0], "bound")
        self.assertEqual(self._labeled_flow(direct)["after-loop"], ("bound", {"empty", "initial"}))

    def test_loop_transfer_through_finally_keeps_conservative_facts(self):
        source = """\
def cleanup(flags):
    for flag in flags:
        try:
            if flag:
                break
            continue
        finally:
            value = 1  # cleanup
    return value  # exit
"""
        self.assertEqual(self._labeled_flow(source)["exit"], ("possibly-bound", {"cleanup"}))
        namespace = {}
        exec(compile(source, "cleanup_loop.py", "exec"), namespace)
        self.assertEqual(namespace["cleanup"]([True]), 1)
        self.assertEqual(namespace["cleanup"]([False]), 1)
        with self.assertRaises(UnboundLocalError):
            namespace["cleanup"]([])

    def test_finally_preserves_each_loop_destination(self):
        source = """\
def cleanup(flags):
    finished = 'initial'  # initial
    for stop in flags:
        observe(finished)  # back-edge
        try:
            if stop:
                finished = 'break'  # break-value
                break
            finished = 'continue'  # continue-value
            continue
        finally:
            observed = finished  # cleanup-read
    else:
        observed = 'else'  # else-value
    return observed  # exit-value
"""
        facts = self._labeled_flow(source)
        self.assertEqual(facts["back-edge"], ("bound", {"initial", "continue-value"}))
        self.assertEqual(facts["cleanup-read"], (
            "bound", {"initial", "break-value", "continue-value"},
        ))
        self.assertEqual(facts["exit-value"], ("bound", {"cleanup-read", "else-value"}))
        seen = []
        namespace = {"observe": seen.append}
        exec(compile(source, "cleanup_destinations.py", "exec"), namespace)
        self.assertEqual(namespace["cleanup"]([False, True]), "break")
        self.assertEqual(seen, ["initial", "continue"])
        self.assertEqual(namespace["cleanup"]([False]), "else")

    def test_exception_target_is_cleared_on_break(self):
        source = """\
def cleanup(sequence):
    error = 'initial'  # initial
    for item in sequence:
        try:
            raise ValueError(item)
        except ValueError as error:
            break
    return error  # exit-value
"""
        self.assertEqual(self._labeled_flow(source)["exit-value"], (
            "possibly-bound", {"initial"},
        ))
        namespace = {}
        exec(compile(source, "handler_loop.py", "exec"), namespace)
        self.assertEqual(namespace["cleanup"]([]), "initial")
        with self.assertRaises(UnboundLocalError):
            namespace["cleanup"]([1])

    def test_exception_group_handlers_observe_only_prior_clauses(self):
        source = """\
def handle(group, observe):
    alias = None  # original-alias
    later = None  # original-later
    try:
        raise group
    except* ValueError as alias:
        observe(later)  # early-read
        result = 5  # early-write
        raise RuntimeError
    except* TypeError:
        observe(result)  # late-read
        observe(alias)  # cleared-alias
        later = 8  # late-write
"""
        facts = self._labeled_flow(source)
        self.assertEqual(facts["early-read"], ("bound", {"original-later"}))
        self.assertEqual(facts["late-read"], ("possibly-bound", {"early-write"}))
        self.assertEqual(facts["cleared-alias"], ("possibly-bound", {"original-alias"}))
        namespace = {}
        exec(compile(source, "exception_group.py", "exec"), namespace)
        events = []
        with self.assertRaises(ExceptionGroup) as caught:
            namespace["handle"](ExceptionGroup("both", [ValueError(), TypeError()]), events.append)
        self.assertEqual(events, [None, 5])
        self.assertEqual([type(error) for error in caught.exception.exceptions], [
            RuntimeError, UnboundLocalError,
        ])

    def test_exception_group_cleanup_keeps_loop_destinations(self):
        source = """\
def handle(flags, observe):
    result = 'initial'  # initial
    for stop in flags:
        observe(result)  # iteration
        try:
            if stop:
                result = 'stop'  # stop
                break
            raise ExceptionGroup('example', [ValueError()])
        except* ValueError:
            result = 'handled'  # handled
        finally:
            selected = result  # cleanup
    else:
        selected = 'else'  # exhausted
    return selected  # exit
"""
        facts = self._labeled_flow(source)
        self.assertEqual(facts["iteration"], ("bound", {"initial", "handled"}))
        self.assertEqual(facts["cleanup"], ("bound", {"initial", "stop", "handled"}))
        self.assertEqual(facts["exit"], ("bound", {"cleanup", "exhausted"}))
        namespace = {}
        exec(compile(source, "exception_group_loop.py", "exec"), namespace)
        observed = []
        self.assertEqual(namespace["handle"]([False, True], observed.append), "stop")
        self.assertEqual(observed, ["initial", "handled"])
        self.assertEqual(namespace["handle"]([False], observed.append), "else")

    def test_if_assignment_expressions_follow_short_circuit_edges(self):
        source = """\
def both(flag, load):
    if flag and (item := load()):  # both definition
        return item  # true and
    return item  # false and

def either(flag, load):
    if flag or not (item := load()):  # either definition
        return item  # true or
    return item  # false or

def ordered(load, check):
    if (item := load()) and check(item):  # ordered definition
        return item  # checked
    return item  # rejected
"""
        self.assertEqual(self._labeled_flow(source), {
            "both definition": ("bound", {""}),
            "true and": ("bound", {"both definition"}),
            "false and": ("possibly-bound", {"both definition"}),
            "either definition": ("bound", {""}),
            "true or": ("possibly-bound", {"either definition"}),
            "false or": ("bound", {"either definition"}),
            "ordered definition": ("bound", {"ordered definition"}),
            "checked": ("bound", {"ordered definition"}),
            "rejected": ("bound", {"ordered definition"}),
        })
        namespace = {}
        exec(compile(source, "conditions.py", "exec"), namespace)
        self.assertEqual(namespace["both"](True, lambda: 1), 1)
        self.assertEqual(namespace["either"](False, lambda: 1), 1)
        self.assertEqual(namespace["ordered"](lambda: 2, lambda item: item == 2), 2)
        for name, flag in (("both", False), ("either", True)):
            with self.assertRaises(UnboundLocalError):
                namespace[name](flag, lambda: 1)

    def test_while_assignment_expressions_flow_through_exhaustion_and_break(self):
        source = """\
def consume(enabled, next_item):
    while enabled and (item := next_item()):  # item definition
        if item == "skip":  # body check
            continue
        seen = item  # seen definition
        break
    else:
        return item  # exhaustion
    return seen  # break exit

def inspect(next_item):
    while (item := next_item()) and item != "stop":  # repeat
        continue
    return item  # last item
"""
        self.assertEqual(self._labeled_flow(source), {
            "item definition": ("bound", {""}),
            "body check": ("bound", {"item definition"}),
            "seen definition": ("bound", {"item definition"}),
            "exhaustion": ("possibly-bound", {"item definition"}),
            "break exit": ("bound", {"seen definition"}),
            "repeat": ("bound", {"repeat"}),
            "last item": ("bound", {"repeat"}),
        })
        namespace = {}
        exec(compile(source, "while_conditions.py", "exec"), namespace)
        self.assertEqual(namespace["consume"](True, iter(["skip", "keep"]).__next__), "keep")
        self.assertIsNone(namespace["consume"](True, iter([None]).__next__))
        self.assertEqual(namespace["inspect"](iter(["skip", "stop"]).__next__), "stop")
        with self.assertRaises(UnboundLocalError):
            namespace["consume"](False, iter([]).__next__)

    def test_match_guards_preserve_assignments_on_success_and_failure(self):
        source = """\
def select(value, enabled):
    match value:
        case int() as number if enabled and (saved := number):  # guard binding
            return saved  # accepted
        case _:
            return saved  # fallback

def inspect(value):
    match value:
        case captured if not (saved := captured):  # capture guard
            return saved  # falsy branch
    return saved  # truthy fallthrough
"""
        self.assertEqual(self._labeled_flow(source), {
            "guard binding": ("bound", {"guard binding"}),
            "accepted": ("bound", {"guard binding"}),
            "fallback": ("possibly-bound", {"guard binding"}),
            "capture guard": ("bound", {"capture guard"}),
            "falsy branch": ("bound", {"capture guard"}),
            "truthy fallthrough": ("bound", {"capture guard"}),
        })
        namespace = {}
        exec(compile(source, "match_conditions.py", "exec"), namespace)
        self.assertEqual(namespace["select"](7, True), 7)
        self.assertEqual(namespace["select"](0, True), 0)
        for value, enabled in ((7, False), ("seven", True)):
            with self.assertRaises(UnboundLocalError):
                namespace["select"](value, enabled)
        self.assertEqual(namespace["inspect"](0), 0)
        self.assertEqual(namespace["inspect"](7), 7)

    def _labeled_flow(self, source):
        context = analyse_source(Path("loop_transfers.py"), source.encode(), None)
        lines = source.splitlines()

        def label(line):
            return lines[line - 1].partition("#")[2].strip()

        return {
            label(fact.reference.span.start.line): (
                fact.status, {label(span.start.line) for span in fact.definitions}
            )
            for fact in context.binding_availability
            if label(fact.reference.span.start.line)
        }

    def test_import_execution_distinguishes_guards_handlers_and_lexical_scopes(self):
        raw = """\
from __future__ import annotations
from typing import TYPE_CHECKING as checking
from importlib import import_module as load
from .plugins import Plugin as Plugin
from .names import *
if not checking:
    import runtime
else:
    import types_only
try:
    import optional
    def delayed():
        import later
except (ImportError, ModuleNotFoundError):
    import fallback
class Container:
    import in_class
    def read(self):
        import in_method
        load(self.module)
def unknown(checking):
    if checking:
        import possibly_runtime
"""
        context = analyse_source(Path("imports.py"), raw.encode(), None)
        facts = {fact.requested: fact for fact in context.import_execution}
        self.assertEqual(facts["__future__.annotations"].kind, "future")
        self.assertEqual(facts[".names.*"].kind, "wildcard")
        self.assertTrue(facts[".plugins.Plugin"].explicit_export)
        self.assertFalse(facts["runtime"].type_checking_guard)
        self.assertTrue(facts["types_only"].type_checking_guard)
        self.assertTrue(facts["possibly_runtime"].conditional)
        self.assertFalse(facts["possibly_runtime"].type_checking_guard)
        self.assertTrue(facts["optional"].import_error_handler)
        self.assertFalse(facts["later"].import_error_handler)
        self.assertTrue(facts["fallback"].in_exception_handler)
        self.assertEqual(facts["in_class"].scopes, ("module", "class"))
        self.assertEqual(facts["in_method"].scopes, ("module", "class", "function"))
        self.assertEqual(facts[None].kind, "dynamic")
        self.assertEqual(facts[None].scopes, facts["in_method"].scopes)
        self.assertEqual(facts["in_method"].span.start.line, 19)

    def test_name_reads_follow_compiler_function_and_closure_lookups(self):
        raw = """\
import math

def outer(values):
    captured = 0
    class Container:
        captured = 1
        read = captured
        def method(self, default=math):
            nonlocal captured
            captured += 1
            items = [item + captured for item in values]
            return items, default, missing, __class__
    return Container
"""
        index = analyse_source(Path("references.py"), raw.encode(), None).bindings
        table = symtable.symtable(raw, "references.py", "exec")
        outer = table.lookup("outer").get_namespace()
        compiler_method = (
            outer.lookup("Container").get_namespace().lookup("method").get_namespace()
        )
        self.assertTrue(compiler_method.lookup("captured").is_free())
        self.assertTrue(compiler_method.lookup("values").is_free())
        self.assertTrue(compiler_method.lookup("items").is_local())
        self.assertTrue(compiler_method.lookup("missing").is_global())

        def owner(read):
            return None if read.owner is None else index.scopes[read.owner].name

        references = {
            (read.span.start.line, read.name): (
                index.scopes[read.scope].name,
                owner(read),
            )
            for read in index.references
        }
        self.assertEqual(
            references,
            {
                (7, "captured"): ("Container", None),
                (8, "math"): ("Container", None),
                (10, "captured"): ("method", "outer"),
                (11, "item"): ("<comprehension>", "<comprehension>"),
                (11, "captured"): ("<comprehension>", "outer"),
                (11, "values"): ("method", "outer"),
                (12, "items"): ("method", "method"),
                (12, "default"): ("method", "method"),
                (12, "missing"): ("method", "<module>"),
                (12, "__class__"): ("method", None),
                (13, "Container"): ("outer", "outer"),
            },
        )

    def test_name_reads_preserve_uncertainty_and_global_barriers(self):
        raw = """\
global_name = 1
def outer():
    global_name = 2
    def middle():
        global global_name
        def leaf():
            return global_name
    return middle
class Generic[T]:
    def method(self):
        return T, self, __private
"""
        index = analyse_source(Path("generic.py"), raw.encode(), None).bindings
        table = symtable.symtable(raw, "generic.py", "exec")
        outer = table.lookup("outer").get_namespace()
        leaf = outer.lookup("middle").get_namespace().lookup("leaf").get_namespace()
        self.assertTrue(leaf.lookup("global_name").is_global())
        references = {read.name: read for read in index.references}
        self.assertEqual(references["global_name"].owner, 0)
        self.assertIsNone(references["T"].owner)
        self.assertIsNone(references["__private"].owner)
        self.assertEqual(references["self"].owner, references["self"].scope)

    def test_class_and_closure_owners_against_symtable(self):
        raw = """\
module = 0
def outer():
    captured = 1
    class _Vault:
        captured = 2
        __hidden = 3
        __dunder__ = 4
        class __:
            __unmangled = 5
            def inside(self):
                __local = 6
        def method(self):
            nonlocal captured
            global module
            captured += 1
            module = 7
    return _Vault
"""
        index = analyse_source(Path("scope.py"), raw.encode(), None).bindings
        table = symtable.symtable(raw, "scope.py", "exec")
        outer = table.lookup("outer").get_namespace()
        vault = outer.lookup("_Vault").get_namespace()
        anonymous_class = vault.lookup("__").get_namespace()
        method = vault.lookup("method").get_namespace()
        inside = anonymous_class.lookup("inside").get_namespace()
        for compiler, scope, excluded in (
            (table, "<module>", set()),
            (outer, "outer", set()),
            (vault, "_Vault", {"_Vault__hidden"}),
            (anonymous_class, "__", set()),
            (inside, "inside", set()),
            (method, "method", set()),
        ):
            owner = next(item.id for item in index.scopes if item.name == scope)
            expected = {
                symbol.get_name()
                for symbol in compiler.get_symbols()
                if symbol.is_local()
            }
            with self.subTest(scope=scope):
                self.assertEqual(
                    {
                        binding.name
                        for binding in index.bindings
                        if binding.scope == owner
                    },
                    expected - excluded,
                )
        self.assertTrue(vault.lookup("_Vault__hidden").is_local())
        self.assertTrue(method.lookup("captured").is_nonlocal())
        self.assertTrue(method.lookup("module").is_declared_global())
        sites = {item.span.start.line: item for item in index.declarations}
        self.assertIsNone(sites[6].owner)
        self.assertEqual(index.scopes[sites[15].owner].name, "outer")
        self.assertEqual(index.scopes[sites[16].owner].kind, "module")

    def test_comprehension_ownership_against_symtable(self):
        raw = """\
def outer(rows):
    retained = [last for row in rows for item in row if (last := item)]
    streamed = (entry for entry in retained)
    return retained, streamed, last
"""
        index = analyse_source(Path("comp.py"), raw.encode(), None).bindings
        table = symtable.symtable(raw, "comp.py", "exec")
        outer = table.lookup("outer").get_namespace()
        (generator,) = outer.get_children()
        self.assertIn(generator.get_name(), ("genexpr", "<genexpr>"))
        self.assertTrue(outer.lookup("last").is_local())
        self.assertTrue(outer.lookup("row").is_local())
        self.assertTrue(outer.lookup("item").is_local())
        self.assertTrue(generator.lookup("entry").is_local())
        self.assertTrue(generator.lookup(".0").is_parameter())
        bindings = {(item.scope, item.name) for item in index.bindings}
        _, function, inlined, lazy = index.scopes
        self.assertTrue({(function.id, "last"), (lazy.id, "entry")} <= bindings)
        self.assertEqual(
            {name for scope, name in bindings if scope == inlined.id}, {"row", "item"}
        )
        self.assertNotIn((function.id, "row"), bindings)
        self.assertNotIn((function.id, "item"), bindings)

    def test_type_parameter_and_annotation_boundaries_against_symtable(self):
        raw = """\
class Box[T]:
    field: T
    type Member[U] = tuple[T, U]
    def identity[V](self, value: V) -> V:
        return value
type Pair[W] = tuple[W, W]
"""
        index = analyse_source(Path("types.py"), raw.encode(), None).bindings
        table = symtable.symtable(raw, "types.py", "exec")
        self.assertTrue(table.lookup("Pair").is_local())
        box_types, pair_types = table.get_children()
        (box,) = box_types.get_children()
        members = {child.get_name(): child for child in box.get_children()}
        for name, scope in (
            ("T", box_types),
            ("U", members["Member"]),
            ("V", members["identity"]),
            ("W", pair_types),
        ):
            with self.subTest(parameter=name):
                self.assertTrue(scope.lookup(name).is_local())
                (site,) = (item for item in index.declarations if item.name == name)
                self.assertEqual(site.kind, "type_parameter")
                self.assertIsNone(site.owner)
        member = next(
            child
            for child in members["Member"].get_children()
            if child.get_type() == "type alias"
        )
        self.assertTrue(member.lookup("T").is_free())
        self.assertTrue(member.lookup("U").is_free())
        owned = {(index.scopes[item.scope].name, item.name) for item in index.bindings}
        self.assertEqual(
            owned,
            {
                ("<module>", "Box"),
                ("<module>", "Pair"),
                ("Box", "field"),
                ("Box", "Member"),
                ("Box", "identity"),
                ("identity", "self"),
                ("identity", "value"),
            },
        )

    def test_lexical_sites_and_owners(self):
        raw = """\
import os.path, sys as system
from .base import helper as assist
café = 1
def outer(first, /, *args, flag=True, **kwargs):
    captured = 2
    class Container:
        captured = 3
        __private = 4
        def method(self):
            nonlocal captured
            global café
            captured += 1
            café += 1
    result = [(saved := item) for item in first]
    return lambda parameter=flag: parameter
"""
        source = analyse_source(Path("example.py"), raw.encode(), None)
        with patch("ast.parse", wraps=ast.parse) as parse:
            index = source.bindings
            self.assertIs(index, source.bindings)
            parse.assert_not_called()
        module, outer, klass, method, comprehension, anonymous = index.scopes
        self.assertEqual(
            [scope.parent for scope in index.scopes], [None, 0, 1, 2, 1, 1]
        )
        sites = {(item.name, item.span.start.line): item for item in index.declarations}
        self.assertEqual(sites["assist", 2].kind, "import")
        self.assertEqual(sites["os", 1].owner, module.id)
        self.assertEqual(sites["system", 1].owner, module.id)
        self.assertEqual(sites["café", 3].span.end.byte_column, len("café".encode()))
        self.assertEqual(sites["method", 9].owner, klass.id)
        self.assertIsNone(sites["__private", 8].owner)
        self.assertEqual(sites["captured", 10].owner, outer.id)
        self.assertEqual(sites["captured", 12].owner, outer.id)
        self.assertEqual(sites["café", 13].owner, module.id)
        self.assertEqual(
            (sites["saved", 14].scope, sites["saved", 14].owner),
            (comprehension.id, outer.id),
        )
        owners = {(binding.scope, binding.name): binding for binding in index.bindings}
        self.assertEqual(len(owners[outer.id, "captured"].declarations), 2)
        self.assertEqual(
            owners[anonymous.id, "parameter"].declarations[0].kind, "parameter"
        )
        self.assertEqual(owners[method.id, "self"].declarations[0].kind, "parameter")
        for name in ("first", "args", "flag", "kwargs"):
            self.assertEqual(owners[outer.id, name].declarations[0].kind, "parameter")

    def test_conditional_and_unsupported_sites(self):
        raw = b"""\
from package import *
type Alias[T] = tuple[T]
def inspect(value):
    declared: str
    try:
        match value:
            case {"item": thing, **rest}: pass
            case [first, *tail]: pass
    except ValueError as error:
        del value
"""
        index = analyse_source(Path("example.py"), raw, None).bindings
        sites = {(item.name, item.kind): item.owner for item in index.declarations}
        self.assertIsNone(sites["*", "wildcard_import"])
        self.assertIsNone(sites["T", "type_parameter"])
        self.assertEqual(sites["Alias", "type_alias"], 0)
        for name in ("thing", "rest", "first", "tail"):
            self.assertEqual(sites[name, "capture"], 1)
        self.assertEqual(sites["error", "exception"], 1)
        self.assertEqual(sites["declared", "annotation"], 1)
        self.assertEqual(sites["value", "deletion"], 1)
        self.assertIsNone(analyse_source(Path("bad.py"), b"return 1", None).bindings)

    def test_rules_share_opt_in_facts_without_executing_source(self):
        seen = []

        def rule(context):
            seen.append(context.bindings)
            return ()

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "example.py")
            path.write_text("raise RuntimeError('target executed')\n", encoding="utf-8")
            with patch("peaches.analysis.index_bindings") as index:
                self.assertTrue(lint(path).passed)
                index.assert_not_called()
            self.assertTrue(
                lint(
                    path,
                    rules=[
                        Rule("B001", rule, requires={"bindings"}),
                        Rule("B002", rule, requires={"bindings"}),
                    ],
                ).passed
            )
            self.assertEqual(len(seen), 2)
            self.assertIs(seen[0], seen[1])
            with self.assertRaisesRegex(RuleError, "must declare the 'bindings'"):
                lint(path, rules=[Rule("B001", rule)])
