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

    def test_percent_format_lints_known_substitutions_without_evaluating_operands(self):
        source = (
            "data = '%(name)s' % (name,)\n"
            "data = '%s %s' % {'name': value}\n"
            "data = '%(name)s' % {'extra': value}\n"
            "data = '%(name)*s' % {'name': value}\n"
            "data = '%*.*f' % (3, value)\n"
            "print('café', '%Q' % value)\n"
            "data = 'escaped %%' % {'ignored': value}\n"
            "data = '%s' % (*args,)\n"
            "data = '%(name)s' % {**mapping, other: value}\n"
            "data = '%s' % ()  # noqa: F507\n"
            "data = 'concat %' 's' % ()\n"
            "data = '%s' % function()\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "sample.py"
            config = root / "pyproject.toml"
            path.write_text(source, encoding="utf-8")
            codes = [f"F{code}" for code in range(501, 510)]
            config.write_text(f"[tool.peaches.lint]\nselect = {codes!r}\n", encoding="utf-8")
            findings = lint(path, config=config).files[0].diagnostics
        self.assertEqual(
            [(item.span.start.line, item.code) for item in findings],
            [
                (1, "F502"), (2, "F503"), (2, "F507"), (3, "F504"), (3, "F505"),
                (4, "F506"), (4, "F508"), (5, "F507"), (6, "F509"), (11, "F507"),
            ],
        )
        self.assertEqual(findings[-2].span.start.byte_column, len("print('café', ".encode()))

    def test_brace_format_checks_structure_without_resolving_fields(self):
        source = (
            "# ruff: noqa: F501\n"
            "print('café', '{'.format(value))\n"
            "bad_index = '{item[]}'.format(item=value)\n"
            "bad_attribute = '{item.}'.format(item=value)\n"
            "too_deep = '{value:{width:{precision}}}'.format(**arguments)\n"
            "nested = '{value:{width}.{precision}f}'.format(**arguments)\n"
            "punctuation_key = '{value[a:b]}'.format(value={'a:b': 1})\n"
            "brace_key = '{value[}]}'.format(value={'}': 1})\n"
            "escaped = '{value:{{}}}'.format(value=custom_value)\n"
            "percent = '%' % value\n"
            "suppressed = '{'.format(value)  # noqa: F521\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            path = folder / "sample.py"
            config = folder / "pyproject.toml"
            path.write_text(source, encoding="utf-8")
            config.write_text('[tool.peaches.lint]\nselect = ["F501", "F521"]\n', encoding="utf-8")
            report = lint(path, config=config)
        diagnostics = report.files[0].diagnostics
        self.assertEqual([item.code for item in diagnostics], ["F521"] * 4)
        self.assertEqual([item.span.start.line for item in diagnostics], [2, 3, 4, 5])
        self.assertEqual(diagnostics[0].span.start.byte_column, len("print('café', ".encode()))
        self.assertFalse(report.passed)

    def test_brace_format_counts_leaf_roots_and_static_arguments(self):
        source = (
            "print('café', '{name}'.format(other=1))\n"
            "data = '{1.name[0]}'.format(first, second)\n"
            "data = '{.name} {[0]}'.format(one)\n"
            "data = '{0:{width}.{precision}f}'.format(value, width=width)\n"
            "data = '{0:{}}'.format(value)\n"
            "data = '{١}'.format(first, second)\n"
            "data = '{name} {1}'.format(*args, **kwargs)\n"
            "data = '{name}'.format(value, **kwargs)\n"
            "data = '{0}'.format(value, other, *args)\n"
            "data = '{:>{}}'.format(value, width)\n"
            "data = '{name}'.format()  # noqa: F524\n"
            "data = '{0[a:b]}'.format(obj)\n"
            "data = ('{name}' ' {0}').format(value, name=name)\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "sample.py"
            config = root / "pyproject.toml"
            path.write_text(source, encoding="utf-8")
            codes = ["F521", "F522", "F523", "F524", "F525"]
            config.write_text(f"[tool.peaches.lint]\nselect = {codes!r}\n", encoding="utf-8")
            findings = lint(path, config=config).files[0].diagnostics
        self.assertEqual(
            [(item.span.start.line, item.code) for item in findings],
            [(1, "F522"), (1, "F524"), (2, "F523"), (3, "F524"), (4, "F524"),
             (5, "F525"), (6, "F523"), (8, "F523"), (9, "F523")],
        )
        self.assertEqual(findings[0].span.start.byte_column, len("print('café', ".encode()))
