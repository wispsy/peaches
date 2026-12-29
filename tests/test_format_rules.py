import tempfile
import unittest
from pathlib import Path

from peaches.rules import lint


class FormatRuleTests(unittest.TestCase):
    def test_percent_format_reports_only_opted_in_literal_syntax_errors(self):
        source = (
            "print('café', '%' % value)\n"
            "bad_key = '%(unclosed' % value\n"
            "large_width = '%2147483648s' % value\n"
            "good = '%(a(b)c)s' % value\n"
            "unsupported_conversion = '%q' % value\n"
            "bytes_operand = b'%' % value\n"
            "suppressed = '%' % value  # noqa: F501\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            path = folder / "sample.py"
            config = folder / "pyproject.toml"
            path.write_text(source, encoding="utf-8")
            config.write_text("[tool.peaches.lint]\n", encoding="utf-8")
            self.assertTrue(lint(path, config=config).passed)
            config.write_text('[tool.peaches.lint]\nselect = ["F501"]\n', encoding="utf-8")
            report = lint(path, config=config)
        diagnostics = report.files[0].diagnostics
        self.assertEqual([item.code for item in diagnostics], ["F501"] * 3)
        self.assertEqual([item.span.start.line for item in diagnostics], [1, 2, 3])
        self.assertEqual(diagnostics[0].span.start.byte_column, len("print('café', ".encode()))
        self.assertFalse(report.passed)
