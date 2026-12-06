import ast
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from peaches import Rule, RuleError, lint
from peaches.analysis import analyse_source


class BindingTests(unittest.TestCase):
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
