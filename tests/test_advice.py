import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from peaches import (
    BUILTIN_ADVISORIES,
    Advisory,
    AdvisoryError,
    Alternative,
    Assessment,
    Certainty,
    Observation,
    SourceEdit,
    advise,
    lint,
)
from peaches.analysis import analyse_source


class AdviceTests(unittest.TestCase):
    def test_reports_direct_list_iterables_in_source_order(self):
        source = """\
raise RuntimeError("source must stay inert")
def outer(lines):
    for entrée in [parse(line) for line in lines]:
        for word in [word for word in entrée]:
            consume(word)
for item in [n for n in range(10)]:
    if item:
        break
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "loop.py")
            path.write_text(source, encoding="utf-8")
            with patch(
                "peaches.analysis.analyse_source", wraps=analyse_source
            ) as parse:
                report = advise(path)
                parse.assert_called_once()
            self.assertFalse(lint(path).files[0].diagnostics)

        self.assertTrue(report.passed)
        first, nested, last = report.files[0].assessments
        self.assertEqual(
            [item.observation.span.start.line for item in (first, nested, last)],
            [3, 4, 6],
        )
        self.assertEqual(first.code, "PCH201")
        prefix = "    for entrée in "
        self.assertEqual(first.observation.span.start.byte_column, len(prefix.encode()))
        self.assertEqual(first.consequences[0].certainty, Certainty.ESTABLISHED)
        alternative, eager = first.alternatives
        self.assertEqual(alternative.advantages[0].certainty, Certainty.INFERRED)
        self.assertEqual(alternative.disadvantages[0].certainty, Certainty.UNKNOWN)
        self.assertFalse(alternative.edits)
        self.assertEqual(first.recommendation.when, alternative.preconditions)
        self.assertEqual(eager.id, "eager")
        self.assertEqual(last.recommendation.alternative, "eager")
        self.assertEqual(last.recommendation.when, ("eager-required",))

    def test_pch201_records_syntax_without_assuming_effects_or_reachability(self):
        source = """\
def collect(values):
    for x in [parse(v) for v in values]:
        for y in values:
            break
        def nested():
            return x
        try:
            cache.append(x)
            raise ValueError
        except ValueError:
            pass
    for x in [v for v in (1, 2) if v]:
        while flag:
            pass
        else:
            break
    for x in [v for v in (*values,)]:
        return x
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "loop.py")
            path.write_text(source, encoding="utf-8")
            first, second, third = advise(path).files[0].assessments
        details = {item.id: item for item in first.evidence}
        self.assertEqual(
            set(details),
            {
                "list", "loop", "raise", "producer-call", "consumer-call", "shared-name",
                "retention-call", "item-cell-read",
            },
        )
        self.assertEqual(details["item-cell-read"].span.start.line, 6)
        self.assertIn("if the exception propagates", details["raise"].statement)
        self.assertEqual(details["retention-call"].span.start.line, 8)
        self.assertEqual(details["consumer-call"].span.start.line, 8)
        risks = first.alternatives[0].risks
        self.assertIn(("producer-call", "consumer-call"), {item.evidence for item in risks})
        self.assertTrue(all(item.certainty is Certainty.INFERRED for item in risks))
        self.assertEqual(first.recommendation.alternative, "generator")
        details = {item.id: item for item in second.evidence}
        self.assertEqual(details["break"].span.start.line, 16)
        self.assertIn("at 2", details["literal-bound"].statement)
        self.assertEqual(second.recommendation.alternative, "eager")
        self.assertEqual(
            {item.id for item in third.evidence}, {"list", "loop", "return", "item-return"}
        )

    def test_pch201_distinguishes_same_spelling_from_a_shared_binding(self):
        source = """\
def collect(values, other):
    for item in [item for item in values]:
        process([values + 1 for values in other])
    for item in [item for item in values]:
        process([element for element in values])
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "loop.py")
            path.write_text(source, encoding="utf-8")
            shadowed, shared = advise(path).files[0].assessments
        self.assertNotIn("shared-name", {item.id for item in shadowed.evidence})
        evidence = next(item for item in shared.evidence if item.id == "shared-name")
        self.assertIn("same lexical binding", evidence.statement)
        self.assertEqual(evidence.span.start.line, 5)

    def test_pch201_distinguishes_iterable_calls_from_item_production(self):
        source = """\
for value in [item for item in initial()]:
    pass
for value in [produce(item) for item in initial()]:
    pass
for value in [(lambda: delayed(item)) for item in values]:
    pass
for value in [(delayed(inner) for inner in inner_values) for item in values]:
    pass
for value in [(lambda arg=default(item): delayed(arg)) for item in values]:
    pass
for value in [inner for item in values for inner in expand(item) if keep(inner)]:
    pass
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "loop.py")
            path.write_text(source, encoding="utf-8")
            assessments = advise(path).files[0].assessments

        calls = [
            {item.id: item.span.start.byte_column for item in assessment.evidence if item.id.endswith("-call")}
            for assessment in assessments
        ]
        self.assertEqual(calls, [
            {"input-call": 31}, {"producer-call": 14, "input-call": 40}, {}, {},
            {"producer-call": 26}, {"producer-call": 52},
        ])

    def test_pch201_excludes_deferred_consumer_calls(self):
        source = """\
for value in [item for item in items]:
    def later():
        record(value)
    deferred = (record(inner) for inner in items)
    callback = lambda: record(value)
for value in [item for item in items]:
    deferred = (record(inner) for inner in get_items())
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "loop.py")
            path.write_text(source, encoding="utf-8")
            deferred, eager = advise(path).files[0].assessments
        self.assertNotIn("consumer-call", {item.id for item in deferred.evidence})
        call = next(item for item in eager.evidence if item.id == "consumer-call")
        self.assertEqual(call.span.start.line, 7)
        self.assertEqual(call.span.start.byte_column, 43)

    def test_pch201_links_body_writes_to_resolved_state_and_item_retention(self):
        source = """\
def observe(cell, output):
    for value in [cell[0] for _ in (0, 1, 2)]:
        output.append(value)
        cell[0] += 1

def remember(items, destination):
    for item in [element for element in items]:
        destination[0] = item

def shadow(cell, other):
    for element in [cell[0] for cell in other]:
        cell[0] = element
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "state.py")
            path.write_text(source, encoding="utf-8")
            observed, retained, shadowed = advise(path).files[0].assessments
        details = {item.id: item for item in observed.evidence}
        self.assertEqual(details["producer-state"].span.start.line, 2)
        self.assertEqual(details["consumer-write"].span.start.line, 4)
        risks = {risk.evidence: risk.certainty for risk in observed.alternatives[0].risks}
        self.assertEqual(risks["producer-state", "consumer-write"], Certainty.INFERRED)
        retention = next(item for item in retained.evidence if item.id == "retention-store")
        self.assertEqual(retention.span.start.line, 8)
        self.assertTrue(any(
            risk.evidence == ("retention-store",) and risk.certainty is Certainty.INFERRED
            for risk in retained.alternatives[0].risks
        ))
        self.assertNotIn("consumer-write", {item.id for item in shadowed.evidence})

        eager, lazy = {}, {}
        exec(compile(source, "state.py", "exec"), eager)
        changed = source.replace("[cell[0] for _ in (0, 1, 2)]", "(cell[0] for _ in (0, 1, 2))")
        exec(compile(changed, "state_lazy.py", "exec"), lazy)
        values = []
        eager["observe"]([0], values)
        self.assertEqual(values, [0, 0, 0])
        values.clear()
        lazy["observe"]([0], values)
        self.assertEqual(values, [0, 1, 2])
        value, destination = object(), [None]
        eager["remember"]([value], destination)
        self.assertIs(destination[0], value)

    def test_pch201_follows_local_aliases_until_they_are_rebound(self):
        source = """\
def retain(items, output):
    for item in [value for value in items]:
        first = item
        second: object = first
        item = None
        output.append(second)
        output[0] = first

def replace(items, output):
    for item in [value for value in items]:
        alias = item
        alias = None
        item = None
        output.append(item)
        output[0] = alias

def ambiguous(items, output, replace):
    for item in [value for value in items]:
        alias = item
        if replace:
            alias = None
        output[0] = alias
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "aliases.py")
            path.write_text(source, encoding="utf-8")
            retained, replaced, ambiguous = advise(path).files[0].assessments
        sites = {item.id: item.span.start.line for item in retained.evidence}
        self.assertEqual(sites["retention-call"], 6)
        self.assertEqual(sites["retention-store"], 7)
        for assessment in (replaced, ambiguous):
            self.assertTrue({"retention-call", "retention-store"}.isdisjoint(
                item.id for item in assessment.evidence
            ))

        namespace = {}
        exec(compile(source, "aliases.py", "exec"), namespace)
        produced = object()
        output = [None]
        namespace["retain"]([produced], output)
        self.assertTrue(all(value is produced for value in output))
        namespace["replace"]([produced], output)
        self.assertIsNone(output[0])
        self.assertIsNone(output[-1])
        namespace["ambiguous"]([produced], output, True)
        self.assertIsNone(output[0])
        namespace["ambiguous"]([produced], output, False)
        self.assertIs(output[0], produced)

    def test_pch201_reports_direct_escape_sites_with_resolved_item_aliases(self):
        source = """\
def send(items, callback):
    for item in [value for value in items]:
        alias = item
        callback(value=alias)
        yield alias

def take(items):
    for item in [value for value in items]:
        alias = item
        return alias

def unrelated(items, callback):
    for item in [value for value in items]:
        alias = item
        other = lambda: callback(alias)
        alias = None
        callback(alias)
        return alias
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "escapes.py")
            path.write_text(source, encoding="utf-8")
            sent, returned, unrelated = advise(path).files[0].assessments
        sites = {item.id: item.span.start.line for item in sent.evidence}
        self.assertEqual(sites["item-call"], 4)
        self.assertEqual(sites["item-yield"], 5)
        risks = {risk.evidence: risk.certainty for risk in sent.alternatives[0].risks}
        self.assertEqual(risks["item-call",], Certainty.INFERRED)
        self.assertEqual(next(
            item.span.start.line for item in returned.evidence if item.id == "item-return"
        ), 10)
        self.assertTrue({"item-call", "item-yield", "item-return"}.isdisjoint(
            item.id for item in unrelated.evidence
        ))

        namespace = {}
        exec(compile(source, "escapes.py", "exec"), namespace)
        produced = object()
        received = []
        def receive(*, value):
            received.append(value)

        self.assertIs(next(namespace["send"]([produced], receive)), produced)
        self.assertEqual(received, [produced])
        self.assertIs(namespace["take"]([produced]), produced)
        self.assertIsNone(namespace["unrelated"]([produced], received.append))
        self.assertIsNone(received[-1])

    def test_pch201_follows_retention_through_immutable_tuples(self):
        source = """\
def retain(items, output, callback):
    for item in [value for value in items]:
        pair = ("label", item)
        nested = (pair,)
        item = None
        callback(value=nested)
        output[0] = pair
        output.append((nested,))
        yield (pair,)

def take(items):
    for item in [value for value in items]:
        return ("label", item)

def replace(items, replace):
    for item in [value for value in items]:
        pair = (item,)
        if replace:
            pair = (None,)
        return pair

def mutate(items):
    for item in [value for value in items]:
        values = [item]
        values.clear()
        return (values,)
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "tuples.py")
            path.write_text(source, encoding="utf-8")
            retained, returned, replaced, mutated = advise(path).files[0].assessments
        sites = {item.id: item.span.start.line for item in retained.evidence}
        self.assertEqual(sites["item-call"], 6)
        self.assertEqual(sites["retention-store"], 7)
        self.assertEqual(sites["retention-call"], 8)
        self.assertEqual(sites["item-yield"], 9)
        self.assertIn("item-return", {item.id for item in returned.evidence})
        for assessment in (replaced, mutated):
            self.assertNotIn("item-return", {item.id for item in assessment.evidence})

        namespace = {}
        exec(compile(source, "tuples.py", "exec"), namespace)
        produced, output, received = object(), [None], []

        def receive(*, value):
            received.append(value)

        self.assertIs(next(namespace["retain"]([produced], output, receive))[0][1], produced)
        self.assertIs(received[0][0][1], produced)
        self.assertIs(output[0][1], produced)
        self.assertIs(output[1][0][0][1], produced)
        self.assertIs(namespace["take"]([produced])[1], produced)
        self.assertEqual(namespace["replace"]([produced], True), (None,))
        self.assertEqual(namespace["mutate"]([produced]), ([],))

    def test_pch201_follows_fresh_lists_at_escape_sites(self):
        source = """\
def retain(items, output, callback):
    for item in [value for value in items]:
        alias = item
        item = None
        callback(([alias],))
        output[0] = [[alias]]
        yield [alias]

def take(items):
    for item in [value for value in items]:
        return [item]

def clear(items):
    for item in [value for value in items]:
        values = [item]
        values.clear()
        return [values]
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "lists.py")
            path.write_text(source, encoding="utf-8")
            retained, returned, cleared = advise(path).files[0].assessments
        self.assertEqual(
            {item.id: item.span.start.line for item in retained.evidence
             if item.id in {"item-call", "retention-store", "item-yield"}},
            {"item-call": 5, "retention-store": 6, "item-yield": 7},
        )
        self.assertIn("item-return", {item.id for item in returned.evidence})
        self.assertNotIn("item-return", {item.id for item in cleared.evidence})

        namespace = {}
        exec(compile(source, "lists.py", "exec"), namespace)
        item, output, received = object(), [None], []
        self.assertIs(next(namespace["retain"]([item], output, received.append))[0], item)
        self.assertIs(received[0][0][0], item)
        self.assertIs(output[0][0][0], item)
        self.assertIs(namespace["take"]([item])[0], item)
        self.assertEqual(namespace["clear"]([item]), [[]])

    def test_pch201_follows_values_in_fresh_dictionaries_with_distinct_keys(self):
        source = """\
def retain(items, output):
    for item in [value for value in items]:
        output.append({"key": [item], "kind": 1})
        return [{"item": item}]

def overwritten(items):
    for item in [value for value in items]:
        return {True: item, 1: None}

def unpacked(items, other):
    for item in [value for value in items]:
        return {"key": item, **other}

def rebound(items):
    for item in [value for value in items]:
        alias = {"key": item}
        alias["key"] = None
        return alias
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "dictionaries.py")
            path.write_text(source, encoding="utf-8")
            retained, *controls = advise(path).files[0].assessments
        self.assertIn("retention-call", {item.id for item in retained.evidence})
        self.assertIn("item-return", {item.id for item in retained.evidence})
        for control in controls:
            self.assertNotIn("item-return", {item.id for item in control.evidence})

        namespace = {}
        exec(compile(source, "dictionaries.py", "exec"), namespace)
        item, output = object(), []
        self.assertIs(namespace["retain"]([item], output)[0]["item"], item)
        self.assertIs(output[0]["key"][0], item)
        self.assertIsNone(namespace["overwritten"]([item])[True])
        self.assertIsNone(namespace["unpacked"]([item], {"key": None})["key"])
        self.assertIsNone(namespace["rebound"]([item])["key"])

    def test_pch201_distinguishes_lambda_defaults_from_deferred_reads(self):
        source = """\
def keep(items, receive):
    for item in [value for value in items]:
        pair = (item,)
        receive(lambda value=pair: value)
        item = None
        return lambda *, value=pair: value

def late(items):
    for item in [value for value in items]:
        function = lambda: item
        item = None
        return function

def replace(items):
    for item in [value for value in items]:
        function = lambda value=item: value
        function.__defaults__ = (None,)
        return function

def ambiguous(items, replace):
    for item in [value for value in items]:
        alias = item
        if replace:
            alias = None
        return lambda value=alias: value
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "captures.py")
            path.write_text(source, encoding="utf-8")
            kept, late, replaced, ambiguous = advise(path).files[0].assessments
        sites = {item.id: item.span.start.line for item in kept.evidence}
        self.assertEqual(sites["item-capture"], 4)
        self.assertEqual(sites["item-call"], 4)
        self.assertEqual(sites["item-return"], 6)
        self.assertTrue(any(
            claim.evidence == ("item-capture",) and claim.certainty is Certainty.INFERRED
            for claim in kept.alternatives[0].risks
        ))
        for assessment in (late, ambiguous):
            self.assertTrue({"item-capture", "item-return"}.isdisjoint(
                item.id for item in assessment.evidence
            ))
        self.assertIn("item-capture", {item.id for item in replaced.evidence})
        self.assertNotIn("item-return", {item.id for item in replaced.evidence})

        namespace = {}
        exec(compile(source, "captures.py", "exec"), namespace)
        item, received = object(), []
        returned = namespace["keep"]([item], received.append)
        self.assertIs(received[0]()[0], item)
        self.assertIs(returned()[0], item)
        self.assertIsNone(namespace["late"]([item])())
        self.assertIsNone(namespace["replace"]([item])())
        self.assertIsNone(namespace["ambiguous"]([item], True)())

    def test_pch201_links_deferred_reads_to_loop_item_cells(self):
        source = """\
def collect(items, callbacks):
    for item in [value for value in items]:
        callbacks.append(lambda: item)

def rebound(items, replacement):
    for item in [value for value in items]:
        alias = (item,)
        def read():
            return alias
        alias = replacement
        return read

def shadow(items, replacement):
    for item in [value for value in items]:
        def read(item):
            return item
        return read

def deferred_only(items):
    for item in [value for value in items]:
        def make():
            return lambda: item
        return make

def deferred_shadow(items):
    for item in [value for value in items]:
        def make(item):
            return lambda: item
        return make

def global_lookup(items):
    global external
    for external in [value for value in items]:
        return lambda: external
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "cells.py")
            path.write_text(source, encoding="utf-8")
            collected, rebound, shadowed, deferred, deferred_shadow, global_lookup = (
                advise(path).files[0].assessments
            )
        cell_read = next(item for item in collected.evidence if item.id == "item-cell-read")
        self.assertEqual(cell_read.span.start.line, 3)
        alias_read = next(item for item in rebound.evidence if item.id == "item-cell-read")
        self.assertEqual(alias_read.span.start.line, 9)
        self.assertTrue(any(
            claim.evidence == ("item-cell-read",) and claim.certainty is Certainty.INFERRED
            for claim in rebound.alternatives[0].risks
        ))
        deferred_read = next(item for item in deferred.evidence if item.id == "item-cell-read")
        self.assertEqual(deferred_read.span.start.line, 22)
        for assessment in (collected, rebound, deferred):
            self.assertTrue({"item-capture", "retention-call", "item-return"}.isdisjoint(
                item.id for item in assessment.evidence
            ))
        for assessment in (shadowed, deferred_shadow, global_lookup):
            self.assertNotIn("item-cell-read", {item.id for item in assessment.evidence})

        namespace = {}
        exec(compile(source, "cells.py", "exec"), namespace)
        first, last, replacement = object(), object(), object()
        callbacks = []
        namespace["collect"]([first, last], callbacks)
        self.assertEqual(len(callbacks), 2)
        self.assertEqual(callbacks[0].__code__.co_freevars, ("item",))
        self.assertIs(callbacks[0].__closure__[0], callbacks[1].__closure__[0])
        self.assertTrue(all(callback() is last for callback in callbacks))
        read = namespace["rebound"]([first], replacement)
        self.assertEqual(read.__code__.co_freevars, ("alias",))
        self.assertIs(read(), replacement)
        self.assertIsNone(namespace["shadow"]([first], replacement).__closure__)
        factory = namespace["deferred_only"]([first])
        reader = factory()
        self.assertEqual(factory.__code__.co_freevars, ("item",))
        self.assertIs(factory.__closure__[0], reader.__closure__[0])
        self.assertIs(reader(), first)
        shadow_factory = namespace["deferred_shadow"]([first])
        self.assertIsNone(shadow_factory.__closure__)
        self.assertIs(shadow_factory(replacement)(), replacement)
        self.assertIsNone(namespace["global_lookup"]([first]).__closure__)

    def test_pch201_tracks_default_and_cell_reads_at_direct_invocations(self):
        source = """\
def read_in_loop(items, replacement):
    for item in [value for value in items]:
        def captured(value=item):
            return value
        read_cell = lambda: item
        item = replacement
        return captured(), read_cell(), (lambda *, value=item: value)()

def read_after_loop(items):
    def read():
        return item
    for item in [value for value in items]:
        pass
    return read()

def escaped(items):
    for item in [value for value in items]:
        def read():
            return item
        return read
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "invocations.py")
            path.write_text(source, encoding="utf-8")
            inside, after, escape = advise(path).files[0].assessments
            functions = runpy.run_path(str(path))

        sites = {detail.id: detail.span.start.line for detail in inside.evidence}
        self.assertEqual(sites["local-default-source"], 3)
        self.assertEqual(sites["local-default-call"], 7)
        self.assertEqual(sites["local-cell-source"], 5)
        self.assertEqual(sites["local-cell-call"], 7)
        sites = {detail.id: detail.span.start.line for detail in after.evidence}
        self.assertEqual(sites["local-cell-source"], 11)
        self.assertEqual(sites["local-cell-call"], 14)
        sites = {detail.id: detail.span.start.line for detail in escape.evidence}
        self.assertEqual(sites["local-closure-escape"], 20)
        self.assertNotIn("local-cell-call", sites)

        first, last, replacement = object(), object(), object()
        self.assertEqual(
            functions["read_in_loop"]([first], replacement), (first, replacement, replacement),
        )
        self.assertIs(functions["read_after_loop"]([first, last]), last)
        with self.assertRaises(NameError):
            functions["read_after_loop"]([])
        self.assertIs(functions["escaped"]([first])(), first)

    def test_pch201_explains_a_local_writer_and_leaves_opaque_calls_open(self):
        source = """\
def local(cell):
    def update():
        cell[0] += 1
    seen = []
    for item in [cell[0] for _ in (0, 1, 2)]:
        seen.append(item)
        update()
    return seen

def opaque(cell, update):
    for item in [cell[0] for _ in (0, 1, 2)]:
        update()

def rebound(cell, replacement, flag):
    def update():
        cell[0] += 1
    if flag:
        update = replacement
    for item in [cell[0] for _ in (0, 1, 2)]:
        update()

def replaced_from_closure(cell, replacement):
    def update():
        cell[0] += 1
    def rebind():
        nonlocal update
        update = replacement
    rebind()
    for item in [cell[0] for _ in (0, 1, 2)]:
        update()

def decorated(cell, decorate):
    @decorate
    def update():
        cell[0] += 1
    for item in [cell[0] for _ in (0, 1, 2)]:
        update()

def async_or_lazy(cell):
    async def asynchronous():
        cell[0] += 1
    def lazy():
        cell[0] += 1
        yield 0
    for item in [cell[0] for _ in (0, 1, 2)]:
        asynchronous()
        lazy()

def generator_default(cell):
    def update():
        def nested(value=(yield 0)):
            return value
        cell[0] += 1
    for item in [cell[0] for _ in (0, 1, 2)]:
        update()

def exposed(cell, expose):
    def update():
        cell[0] += 1
    expose(update)
    for item in [cell[0] for _ in (0, 1, 2)]:
        update()
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "writers.py")
            path.write_text(source, encoding="utf-8")
            local, *controls = advise(path).files[0].assessments
            eager = runpy.run_path(str(path))["local"]
            lazy_path = Path(temporary, "generator.py")
            lazy_path.write_text(source.replace(
                "[cell[0] for _ in (0, 1, 2)]", "(cell[0] for _ in (0, 1, 2))",
            ), encoding="utf-8")
            lazy = runpy.run_path(str(lazy_path))["local"]

        evidence = {item.id: item.span.start.line for item in local.evidence}
        self.assertEqual(evidence["local-call-write"], 3)
        self.assertEqual(evidence["local-call-producer"], 5)
        self.assertEqual(evidence["local-call-site"], 7)
        self.assertTrue(any(
            claim.evidence == ("local-call-producer", "local-call-site", "local-call-write")
            for claim in local.alternatives[0].risks
        ))
        for control in controls:
            identifiers = {item.id for item in control.evidence}
            self.assertIn("consumer-call", identifiers)
            self.assertNotIn("local-call-write", identifiers)

        self.assertEqual(eager([0]), [0, 0, 0])
        self.assertEqual(lazy([0]), [0, 1, 2])

    def test_pch201_effect_order_and_exception_timing_against_cpython(self):
        eager_source = """\
def execute(input_values, produce, consume):
    for value in [produce(item) for item in input_values()]:
        consume(value)
"""
        lazy_source = eager_source.replace(
            "[produce(item) for item in input_values()]",
            "(produce(item) for item in input_values())",
        )
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        eager = root / "eager.py"
        lazy = root / "lazy.py"
        eager.write_text(eager_source, encoding="utf-8")
        lazy.write_text(lazy_source, encoding="utf-8")
        assessment, = advise(eager).files[0].assessments
        details = {item.id: item for item in assessment.evidence}
        self.assertTrue({"input-call", "producer-call", "consumer-call"} <= details.keys())
        self.assertTrue(all(risk.certainty is Certainty.INFERRED for risk in assessment.alternatives[0].risks))

        def run(path, failure):
            events = []

            def input_values():
                events.append("input")
                if failure == "input":
                    raise ValueError("input")
                return (1, 2)

            def produce(item):
                events.append(f"produce {item}")
                if failure == "produce" and item == 2:
                    raise ValueError("produce")
                return item

            def consume(item):
                events.append(f"consume {item}")

            execute = runpy.run_path(str(path))["execute"]
            try:
                execute(input_values, produce, consume)
            except ValueError as error:
                events.append(f"raise {error}")
            return events

        self.assertEqual(run(eager, None), ["input", "produce 1", "produce 2", "consume 1", "consume 2"])
        self.assertEqual(run(lazy, None), ["input", "produce 1", "consume 1", "produce 2", "consume 2"])
        self.assertEqual(run(eager, "produce"), ["input", "produce 1", "produce 2", "raise produce"])
        self.assertEqual(run(lazy, "produce"), ["input", "produce 1", "consume 1", "produce 2", "raise produce"])
        for path in (eager, lazy):
            self.assertEqual(run(path, "input"), ["input", "raise input"])

    def test_skips_non_candidates_and_shares_discovery_and_errors(self):
        source = """\
async def transform(source):
    for value in [value async for value in source]: pass
    for value in [await compute(value) for value in ()]: pass
    for value in (value for value in ()): pass
    for value in [1, 2]: pass
    values = [value for value in ()]
    values = list(source)
    for value in values: pass
"""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "negative.py").write_text(source, encoding="utf-8")
            (root / "excluded.py").write_text(
                "for x in [y for y in z]: pass\n", encoding="utf-8"
            )
            (root / "invalid.py").write_bytes(b"return 1\n")
            config = root / "pyproject.toml"
            config.write_text(
                '[tool.peaches]\nexclude = ["excluded.py"]\n', encoding="utf-8"
            )
            report = advise(config=config)

        self.assertFalse(report.passed)
        invalid, negative = report.files
        self.assertTrue(invalid.path.endswith("/invalid.py"))
        self.assertEqual(invalid.diagnostics[0].code, "PY001")
        self.assertFalse(invalid.assessments)
        self.assertTrue(negative.path.endswith("/negative.py"))
        self.assertFalse(negative.assessments)
        self.assertFalse(negative.diagnostics)

    def test_pch201_distinguishes_a_single_traversal_from_reuse_and_escape(self):
        source = """\
def single(source):
    values = [compute(item) for item in source]
    for item in values:
        consume(item)

def repeat(source):
    values = [compute(item) for item in source]
    for item in values:
        consume(item)
    for item in values:
        verify(item)

def escape(source):
    values = [compute(item) for item in source]
    for item in values:
        consume(item)
    return values
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "loop.py")
            path.write_text(source, encoding="utf-8")
            single, repeat, escape = advise(path).files[0].assessments
        self.assertEqual(single.recommendation.alternative, "generator")
        self.assertIn("single-consumption", single.recommendation.when)
        self.assertIn("producer-call", {item.id for item in single.evidence})
        self.assertEqual(repeat.recommendation.alternative, "eager")
        self.assertIn("repeated-traversal", {item.id for item in repeat.evidence})
        self.assertIn("needs-materialization", repeat.recommendation.when)
        self.assertEqual(escape.recommendation.alternative, "eager")
        self.assertIn("other-use", {item.id for item in escape.evidence})

    def test_pch201_tracks_local_collection_copies_and_exposure(self):
        source = """\
def collect(source, observer):
    values = [item for item in source]
    alias = values
    second = alias
    for item in second:
        if item == 0:
            alias.append(2)
            second[1] = 3
        observer(item)
    for item in values:
        observer(item)
    return second

def single(source, observer):
    values = [item for item in source]
    alias = values
    for item in alias:
        observer(item)
    def unrelated(alias):
        alias.clear()
        return alias
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "loop.py")
            path.write_text(source, encoding="utf-8")
            changed, single = advise(path).files[0].assessments
            collect = runpy.run_path(str(path))["collect"]
            seen = []
            self.assertEqual(collect((0, 1), seen.append), [0, 3, 2])
            self.assertEqual(seen, [0, 3, 2, 0, 3, 2])

        evidence = {item.id: item.span.start.line for item in changed.evidence}
        self.assertEqual(evidence["collection-alias"], 3)
        self.assertEqual(evidence["collection-write"], 7)
        self.assertEqual(evidence["repeated-traversal"], 10)
        self.assertEqual(evidence["collection-escape"], 12)
        self.assertEqual(changed.recommendation.alternative, "eager")
        self.assertEqual(single.recommendation.alternative, "generator")
        self.assertFalse(
            {"collection-write", "collection-escape", "other-use"}
            & {item.id for item in single.evidence}
        )

    def test_pch201_does_not_treat_ambiguous_copies_as_proven_storage(self):
        source = """\
def rebind(source, flag):
    values = [item for item in source]
    alias = values
    for item in values:
        pass
    if flag:
        alias = []
    alias.append(42)
    return alias

def method_reference(source):
    values = [item for item in source]
    alias = values
    for item in alias:
        pass
    return alias.append
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "loop.py")
            path.write_text(source, encoding="utf-8")
            method_reference, = advise(path).files[0].assessments
        evidence = {item.id for item in method_reference.evidence}
        self.assertIn("other-use", evidence)
        self.assertNotIn("collection-write", evidence)

    def test_pch206_reports_supported_builtins_and_skips_shadowed_calls(self):
        source = """\
def builtin(xs):
    return (
        sum([v for v in xs], start=10),
        min([v for v in xs], default=0),
        max([v for v in xs], key=str),
        any([v for v in xs]),
        all([v for v in xs]),
    )

def shadowed(xs, sum):
    sum([v for v in xs])
    min([v for v in xs], 10)
    max([v for v in xs], **options)
    any([v for v in xs], unexpected=True)
    all([v for v in xs], 1)

async def asynchronous(xs):
    return any([v async for v in xs])
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "reducers.py")
            path.write_text(source, encoding="utf-8")
            findings = advise(path).files[0].assessments
        self.assertEqual(len(findings), 5)
        for name, finding in zip(("sum", "min", "max", "any", "all"), findings, strict=True):
            with self.subTest(reducer=name):
                self.assertEqual(finding.code, "PCH206")
                self.assertIn(name, finding.observation.statement)
                self.assertEqual(finding.consequences[0].certainty, Certainty.ESTABLISHED)
                generator = finding.alternatives[0]
                self.assertEqual(finding.recommendation.when, generator.preconditions)
                self.assertEqual("short-circuit" in generator.preconditions, name in {"any", "all"})
                self.assertFalse(generator.edits)

    def test_pch206_distinguishes_a_namespace_lookup_from_dynamic_binding(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "reducers.py")
            for namespace_use, expected in (
                ("collector = globals()[name]", 1),
                ("globals()['sum'] = custom_reduce", 0),
                ("namespace = globals()", 0),
                ("exec(config)", 0),
                ("from custom import *", 0),
            ):
                with self.subTest(namespace_use=namespace_use):
                    path.write_text(
                        f"def collect(xs): return sum([v for v in xs])\n{namespace_use}\n",
                        encoding="utf-8",
                    )
                    self.assertEqual(len(advise(path).files[0].assessments), expected)

    def test_pch206_cpython_controls_for_order_and_exceptions(self):
        events = []

        def produce(value):
            events.append(("produce", value))
            if value == 3:
                raise StopIteration("producer exhausted")
            return value

        def key(value):
            events.append(("key", value))
            return value

        values = (1, 2)
        eager = max([produce(value) for value in values], key=key)
        self.assertEqual(events, [("produce", 1), ("produce", 2), ("key", 1), ("key", 2)])
        events.clear()
        lazy = max((produce(value) for value in values), key=key)
        self.assertEqual(eager, lazy)
        self.assertEqual(events, [("produce", 1), ("key", 1), ("produce", 2), ("key", 2)])
        events.clear()

        def start():
            events.append(("start", 10))
            return 10

        eager = sum([produce(value) for value in values], start())
        self.assertEqual(events, [("produce", 1), ("produce", 2), ("start", 10)])
        events.clear()
        lazy = sum((produce(value) for value in values), start())
        self.assertEqual(eager, lazy)
        self.assertEqual(events, [("start", 10), ("produce", 1), ("produce", 2)])
        events.clear()

        values = (1, 3)
        with self.assertRaisesRegex(StopIteration, "producer exhausted"):
            any([produce(value) for value in values])
        self.assertEqual(events, [("produce", 1), ("produce", 3)])
        events.clear()
        self.assertTrue(any(produce(value) for value in values))
        self.assertEqual(events, [("produce", 1)])
        with self.assertRaisesRegex(RuntimeError, "generator raised StopIteration"):
            sum(produce(value) for value in values)

    def test_pch207_explains_direct_iteration_and_snapshot_dependence(self):
        source = """\
def stream(items, sink):
    for item in tuple(items):
        sink(item)
        break

def snapshot(items):
    def append_once():
        items.append(2)
    seen = []
    for item in list(items):
        seen.append(item)
        if item == 1:
            append_once()
    return seen

def mapping_snapshot(items):
    for item in list(items):
        items.setdefault(item + 1, None)

def view_snapshot(items, remove):
    for value in list(items.values()):
        remove(items, value)

def rebind(items):
    for item in list(items):
        items = [item]

def shadowed(items, list):
    for item in list(items):
        pass

def unknown(items):
    for item in tuple(*items):
        pass
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "iteration.py")
            path.write_text(source, encoding="utf-8")
            stream, snapshot, mapping, view, rebind = advise(path).files[0].assessments
            eager = runpy.run_path(str(path))
            path.write_text(
                source.replace("in list(items)", "in items").replace("in tuple(items)", "in items"),
                encoding="utf-8",
            )
            direct = runpy.run_path(str(path))
        for assessment in (stream, snapshot, mapping, view, rebind):
            self.assertEqual(assessment.code, "PCH207")
            self.assertTrue(all(not alternative.edits for alternative in assessment.alternatives))
        self.assertIn("early-exit", {site.id for site in stream.evidence})
        self.assertEqual(stream.recommendation.alternative, "direct")
        self.assertIn("source-change", {site.id for site in snapshot.evidence})
        self.assertEqual(snapshot.recommendation.alternative, "snapshot")
        self.assertEqual(mapping.recommendation.alternative, "snapshot")
        self.assertIn("possible-view", {site.id for site in view.evidence})
        self.assertEqual(view.recommendation.alternative, "snapshot")
        self.assertEqual(rebind.recommendation.alternative, "direct")
        items = {1: None}
        eager["mapping_snapshot"](items)
        self.assertEqual(items, {1: None, 2: None})
        with self.assertRaisesRegex(RuntimeError, "dictionary changed size during iteration"):
            direct["mapping_snapshot"]({1: None})
        self.assertEqual(eager["snapshot"]([1]), [1])
        self.assertEqual(direct["snapshot"]([1]), [1, 2])

        def values():
            yield "first"
            raise ValueError("late")

        observed = []
        with self.assertRaisesRegex(ValueError, "late"):
            eager["stream"](values(), observed.append)
        self.assertEqual(observed, [])
        direct["stream"](values(), observed.append)
        self.assertEqual(observed, ["first"])

    def test_pch208_tracks_stable_membership_aliases_and_keeps_mutating_lists(self):
        source = """\
def stable(probes):
    members = [1, 2, 3]
    alias = members
    for probe in probes:
        if probe not in alias:
            yield probe

def mutating(probes):
    members = [0, 1]
    alias = members
    for probe in probes:
        if probe in alias:
            yield probe
        members.append(probe)

def unhashable(probes):
    members = [[0], [1]]
    for probe in probes:
        if probe in members:
            yield probe

def inline(probes):
    for probe in probes:
        while probe in ("a", "b", "c", "d"):
            yield probe
            break

def small_inline(probes):
    for probe in probes:
        if probe in ("a", "b", "c"):
            yield probe

def unknown(probes, collection):
    for probe in probes:
        if probe in collection:
            yield probe

def rebuilt(probes, build):
    for probe in probes:
        collection = [build(), build()]
        if probe in collection:
            yield probe

def ambiguous(probes, replace):
    collection = [1, 2]
    if replace:
        collection = [3, 4]
    for probe in probes:
        if probe in collection:
            yield probe
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "membership.py")
            path.write_text(source, encoding="utf-8")
            stable, mutating, unhashable, inline = advise(path).files[0].assessments
            sequence = runpy.run_path(str(path))
            path.write_text(source.replace("alias = members", "alias = set(members)"), encoding="utf-8")
            indexed = runpy.run_path(str(path))
        for assessment in (stable, mutating, unhashable, inline):
            self.assertEqual(assessment.code, "PCH208")
            self.assertTrue(all(not alternative.edits for alternative in assessment.alternatives))
        self.assertEqual(stable.recommendation.alternative, "index")
        self.assertEqual(inline.recommendation.alternative, "index")
        self.assertEqual(
            stable.recommendation.when, stable.alternatives[0].preconditions,
        )
        self.assertIn("sequence-change", {site.id for site in mutating.evidence})
        self.assertEqual(mutating.recommendation.alternative, "sequence")
        self.assertIn("unhashable-value", {site.id for site in unhashable.evidence})
        self.assertEqual(unhashable.recommendation.alternative, "sequence")
        self.assertEqual(list(sequence["stable"]([0, 1, 4])), list(indexed["stable"]([0, 1, 4])))
        self.assertEqual(list(sequence["mutating"]([2, 2])), [2])
        self.assertEqual(list(indexed["mutating"]([2, 2])), [])
        self.assertEqual(list(sequence["unhashable"]([[1], [2]])), [[1]])
        with self.assertRaises(TypeError):
            set([[0], [1]])

    def test_pch208_distinguishes_sequence_comparisons_from_set_hashing(self):
        events = []

        class Key:
            def __init__(self, name):
                self.name = name

            def __eq__(self, other):
                events.append(("compare", self.name, other.name))
                return self.name == other.name

            def __hash__(self):
                events.append(("hash", self.name))
                return 1 if self.name == "first" else 2

        keys = [Key("first"), Key("match")]
        probe = Key("match")
        self.assertIn(probe, keys)
        self.assertEqual(events, [("compare", "first", "match"), ("compare", "match", "match")])
        events.clear()
        index = set(keys)
        self.assertIn(probe, index)
        self.assertEqual(events[:3], [("hash", "first"), ("hash", "match"), ("hash", "match")])
        self.assertNotIn(("compare", "first", "match"), events)

    def test_collection_proposals_are_opt_in_and_use_utf8_coordinates(self):
        source = """\
for entrée in [
    item  # retain this comment
    for item in inputs
]:
    consume(entrée)
total = sum([len(v) for v in inputs], start=1)

def reused(inputs):
    saved = [item for item in inputs]
    for item in saved:
        consume(item)
    return saved
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "proposal.py")
            path.write_text(source, encoding="utf-8")
            ordinary = advise(path).files[0].assessments
            loop, reducer, shared = advise(path, include_proposals=True).files[0].assessments

        self.assertTrue(all(not alt.edits for item in ordinary for alt in item.alternatives))
        self.assertEqual([loop.code, reducer.code, shared.code], ["PCH201", "PCH206", "PCH201"])
        self.assertFalse(shared.alternatives[0].edits)
        for item in (loop, reducer):
            opening, closing = item.alternatives[0].edits
            self.assertEqual(opening.span.start, item.observation.span.start)
            self.assertEqual(closing.span.end, item.observation.span.end)
            for edit, expected, replacement in ((opening, "[", "("), (closing, "]", ")")):
                raw = source.encode("utf-8")
                self.assertEqual(raw[edit.span.start.byte_offset:edit.span.end.byte_offset].decode(), expected)
                self.assertEqual((edit.expected, edit.replacement, edit.safety), (expected, replacement, "unsafe"))
        self.assertEqual(loop.alternatives[0].edits[0].span.start.byte_column, len("for entrée in ".encode()))

    def test_preview_validates_candidates_separately_and_rejects_stale_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "preview.py")
            original = "# coding: latin-1\r\né = sum([n for n in (1, 2)])"
            path.write_bytes(original.encode("latin-1"))
            report = advise(path, preview=True)
            self.assertTrue(report.passed)
            preview, = report.previews
            self.assertEqual((preview.code, preview.alternative), ("PCH206", "generator"))
            self.assertIn("+é = sum((n for n in (1, 2)))", preview.diff)
            self.assertIn("No newline at end of file", preview.diff)
            self.assertEqual(path.read_bytes(), original.encode("latin-1"))

            def candidates(context):
                node = context.tree.body[0].value
                span = context.span(node)
                expected = "sum([n for n in (1, 2)])"
                yield Assessment("EXAMPLE001", Observation("Test proposals", span), alternatives=(
                    Alternative("invalid", "Invalid syntax", edits=(SourceEdit(span, "(", expected, "unsafe"),)),
                    Alternative("valid", "Valid change", edits=(SourceEdit(span, "3", expected, "unsafe"),)),
                ))

            report = advise(path, advisories=[Advisory("EXAMPLE001", candidates, {"tree"})], preview=True)
            self.assertFalse(report.passed)
            invalid, valid = report.previews
            self.assertIsNone(invalid.diff)
            self.assertIn("PY001", invalid.problem)
            self.assertIn("+é = 3", valid.diff)

            def stale(context):
                path.write_bytes(original.encode("latin-1") + b"\r\n# changed")
                yield from candidates(context)

            report = advise(path, advisories=[Advisory("EXAMPLE001", stale, {"tree"})], preview=True)
            self.assertFalse(report.passed)
            self.assertIn("source changed since preview", report.previews[1].problem)
            self.assertIsNone(report.previews[1].diff)

    def test_registered_advisories_share_facts_and_receive_isolated_trees(self):
        indexes = []

        def evaluate(code):
            def inspect(context):
                indexes.append(context.bindings)
                tree = context.tree
                observation = Observation(
                    "Found a loop.", context.span(tree.body[0].iter)
                )
                tree.body.clear()
                yield Assessment(code, observation)

            return inspect

        first = Advisory("EXAMPLE001", evaluate("EXAMPLE001"), {"tree", "bindings"})
        second = Advisory("EXAMPLE002", evaluate("EXAMPLE002"), {"tree", "bindings"})
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "loop.py")
            path.write_text("for x in [y for y in z]: pass\n", encoding="utf-8")
            with patch(
                "peaches.analysis.deepcopy", side_effect=AssertionError("copied")
            ):
                self.assertEqual(advise(path).files[0].assessments[0].code, "PCH201")
            report = advise(path, advisories=[second, *BUILTIN_ADVISORIES, first])
            self.assertEqual(
                [item.code for item in report.files[0].assessments],
                ["EXAMPLE001", "EXAMPLE002", "PCH201"],
            )
            self.assertEqual(len(indexes), 2)
            self.assertIs(indexes[0], indexes[1])
            self.assertFalse(advise(path, advisories=[]).files[0].assessments)

    def test_advisory_errors_include_code_and_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "loop.py")
            path.write_text("for x in [y for y in z]: pass\n", encoding="utf-8")
            advisory = Advisory("EXAMPLE001", lambda context: context.tree)
            with self.assertRaisesRegex(ValueError, "Duplicate advisory identifiers"):
                advise(path, advisories=[advisory, advisory])
            with self.assertRaisesRegex(
                AdvisoryError, "EXAMPLE001.*loop.py.*declare the 'tree'"
            ):
                advise(path, advisories=[advisory])
            with self.assertRaisesRegex(
                AdvisoryError, "Expected an Assessment with code EXAMPLE001"
            ):
                advise(path, advisories=[Advisory("EXAMPLE001", lambda _: [None])])
            path.write_text("return 1\n", encoding="utf-8")
            self.assertFalse(advise(path, advisories=[advisory]).passed)
