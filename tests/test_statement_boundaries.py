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
