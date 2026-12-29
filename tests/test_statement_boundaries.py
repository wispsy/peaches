import tempfile
import unittest
from pathlib import Path

from peaches.rules import lint


class StatementBoundaryTests(unittest.TestCase):
    def lint_source(self, source, codes):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "sample.py"
            config = root / "peaches.toml"
            path.write_bytes(source.encode("utf-8"))
            config.write_text(f"[tool.peaches.lint]\nselect = {codes!r}\n", encoding="utf-8")
            return lint(path, config=config).files[0].diagnostics

    def test_starred_assignment_enforces_cpython_prefix_limit(self):
        def assignment(count):
            names = ", ".join(f"item{index}" for index in range(count))
            return f"{names}, *rest = values\n"

        self.assertFalse(self.lint_source(assignment(255), ["F621", "F622"]))
        diagnostics = self.lint_source(assignment(256), ["F621", "F622"])
        self.assertEqual({item.code for item in diagnostics}, {"F621", "PY001"})
        finding = next(item for item in diagnostics if item.code == "F621")
        self.assertEqual(finding.span.start.byte_column, 0)
        self.assertTrue(finding.span.end.byte_column > 0)

    def test_starred_assignment_uses_store_context_and_preserves_compiler_error(self):
        source = (
            "items = (*left, *right)\n"
            "café, (*early, *late) = values\n"
            "for (*first, *last) in groups:  # noqa: F622\n"
            "    pass\n"
            "parts = [a for a, *mid, *end in groups]\n"
        )
        findings = self.lint_source(source, ["F621", "F622"])
        self.assertEqual(sum(item.code == "PY001" for item in findings), 1)
        stars = [item.span.start for item in findings if item.code == "F622"]
        self.assertEqual([(item.line, item.byte_column) for item in stars], [(2, 7), (5, 15)])

    def test_controls_distinguish_loop_else_nested_scopes_and_function_headers(self):
        source = (
            "for item in items:\n"
            "    def invalid(value=(yield from items)):\n"
            "        break\n"
            "    class Inner:\n"
            "        continue\n"
            "        return value\n"
            "else:\n"
            "    continue  # noqa: F702\n"
            "while active:\n"
            "    for item in items:\n"
            "        pass\n"
            "    else:\n"
            "        break\n"
            "factory = lambda: (yield 'ready')\n"
        )
        diagnostics = self.lint_source(source, ["F701", "F702", "F704", "F706"])
        self.assertEqual(sum(item.code == "PY001" for item in diagnostics), 1)
        self.assertEqual(
            [(item.span.start.line, item.code) for item in diagnostics if item.code != "PY001"],
            [(2, "F704"), (3, "F701"), (5, "F702"), (6, "F706")],
        )

    def test_bare_except_order_highlights_keyword_and_preserves_compiler_failure(self):
        source = "try:\n    work()\nexcept:\n    recover()\nexcept RuntimeError:\n    pass\n"
        diagnostics = self.lint_source(source, ["F707"])
        self.assertEqual({item.code for item in diagnostics}, {"F707", "PY001"})
        span = next(item.span for item in diagnostics if item.code == "F707")
        self.assertEqual((span.start.line, span.start.byte_column, span.end.byte_column), (3, 0, 6))
        suppressed = self.lint_source(source.replace("except:", "except:  # noqa: F707"), ["F707"])
        self.assertEqual([item.code for item in suppressed], ["PY001"])

    def test_print_redirection_requires_a_resolved_builtin(self):
        source = (
            "import builtins as base\n"
            "from builtins import print as emit\n"
            "print >> stream, value\n"
            "café = (base.print >> stream)\n"
            "def writer():\n"
            "    emit >> stream\n"
            "    print(value, file=stream)\n"
            "def parameter(print):\n"
            "    return print >> stream\n"
            "def later_local():\n"
            "    print >> stream\n"
            "    print = formatter\n"
            "bits >> stream\n"
            "print >> stream  # noqa: F633\n"
        )
        diagnostics = self.lint_source(source, ["F633"])
        self.assertEqual([(item.span.start.line, item.code) for item in diagnostics], [(3, "F633"), (4, "F633"), (6, "F633")])
        self.assertEqual(diagnostics[1].span.start.byte_column, len("café = (".encode()))

    def test_print_redirection_refuses_maybe_shadowed_module_name(self):
        source = "if enabled:\n    print = writer\nprint >> stream\n"
        self.assertFalse(self.lint_source(source, ["F633"]))
