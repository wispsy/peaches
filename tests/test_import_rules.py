import tempfile
import unittest
from pathlib import Path

from peaches.builtins import RULE_CATALOG
from peaches.rules import lint


def lint_source(source, *codes):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        path = root / "sample.py"
        path.write_text(source, encoding="utf-8")
        config = root / "peaches.toml"
        config.write_text("", encoding="utf-8")
        selected = [rule for rule in RULE_CATALOG if rule.code in codes]
        return lint(path, config=config, rules=selected).files[0]


class ImportRuleTests(unittest.TestCase):
    def test_loop_targets_use_lexical_imports_and_report_one_rebinding(self):
        file = lint_source(
            "from sample import café, nested\n"
            "for flag, *café in values:\n    pass\n"
            "for café in values:\n    pass\n"
            "def consumer():\n    for nested in values:\n        pass\n",
            "F402",
        )
        self.assertEqual([item.code for item in file.diagnostics], ["F402", "F402"])
        self.assertEqual([(d.span.start.line, d.span.start.byte_column) for d in file.diagnostics],
                         [(2, 11), (7, 8)])

    def test_loop_import_shadowing_respects_rebinding_and_scope(self):
        file = lint_source(
            "import item\n"
            "def consume(item):\n    for item in values:\n        pass\n"
            "if condition:\n    import optional\n"
            "for optional in values:\n    pass\n"
            "item = 1\nfor item in values:\n    pass\n"
            "import hidden\nfor hidden in values:  # noqa: F402\n    pass\n",
            "F402",
        )
        self.assertFalse(file.diagnostics)
