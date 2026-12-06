import ast
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from peaches.analysis import AnalysisSession, analyse_source
from peaches.discovery import select_sources


class AnalysisTests(unittest.TestCase):
    def test_session_reads_each_selected_file_once_and_only_on_iteration(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / "a.py"
            second = root / "b.py"
            first.write_bytes(b"import math\n")
            second.write_bytes(b"b = 1  \n")
            session = AnalysisSession(select_sources([second, first, first]))
            with patch(
                "peaches.analysis.analyse_source", wraps=analyse_source
            ) as parse:
                files = session.files()
                parse.assert_not_called()
                context = next(files)
                self.assertEqual(context.path, first.as_posix())
                parse.assert_called_once()

                ((path, raw, context),) = session.files_for_editing()
                self.assertEqual(path, second)
                self.assertEqual(raw, b"b = 1  \n")
                self.assertEqual(context.source, raw.decode())
                self.assertEqual(list(files), [])
                self.assertEqual(parse.call_count, 2)

    def test_one_parse_for_encoding_tokens_tree_and_nested_scopes(self):
        raw = (
            "# coding: latin-1\r\n"
            "import math\r\n"
            "def outer():\r\n"
            "    café = 1\r\n"
            "    def inner():\r\n"
            "        nonlocal café\r\n"
            "        return [(lambda: i) for i in range(café)]\r\n"
        ).encode("latin-1")
        with patch("ast.parse", wraps=ast.parse) as parse:
            context = analyse_source(Path("encoded.py"), raw, None)
            tree = context.tree
            self.assertIn("café", context.source)
            self.assertEqual(context.imports[0].names[0].name, "math")
            self.assertTrue(any(token.text == "café" for token in context.tokens))
            module = context.scope
            self.assertIs(module, context.scope)
            (outer,) = module.children
            (inner,) = outer.children
            (comprehension,) = inner.children
            (anonymous,) = comprehension.children
            self.assertEqual(
                (outer.kind, inner.name, anonymous.kind),
                ("function", "inner", "lambda"),
            )
            self.assertEqual(inner.declarations[0].names, ("café",))
            tree.body.clear()
            self.assertEqual(len(context.tree.body), 2)
            parse.assert_called_once()

    def test_invalid_and_incomplete_sources(self):
        for raw, code, has_tokens in (
            (b"if True:\n", "PY001", False),
            (b"return 1\n", "PY001", True),
            (b"# coding: unknown\n", "PY002", False),
        ):
            with self.subTest(raw=raw):
                context = analyse_source(Path("invalid.py"), raw, None)
                self.assertIsNone(context.tree)
                self.assertIsNone(context.scope)
                self.assertFalse(context.imports)
                self.assertEqual(bool(context.tokens), has_tokens)
                self.assertEqual(context.diagnostics[0].code, code)
