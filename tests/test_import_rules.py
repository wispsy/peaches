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

    def test_future_placement_recovers_from_compile_failure(self):
        file = lint_source(
            "value = 0\n"
            "from __future__ import annotations\n"
            "if enabled:\n    from __future__ import division\n"
            "def example():\n    from __future__ import print_function  # noqa: F404\n",
            "F404", "F821",
        )
        self.assertFalse(file.imports)
        by_code = [(item.code, item.span.start.line) for item in file.diagnostics]
        self.assertEqual(sorted(by_code), [("F404", 2), ("F404", 4), ("PY001", 2)])

    def test_unparseable_python_runs_no_recovery_rules(self):
        file = lint_source("from __future__ import (\n", "F404")
        self.assertEqual([item.code for item in file.diagnostics], ["PY001"])

    def test_unknown_future_feature_and_nested_wildcard_keep_syntax_diagnostic(self):
        file = lint_source(
            "from __future__ import α as alias, division\n"
            "class Example:\n    from .module import *  # noqa: F406\n"
            "async def example():\n    from library import *\n",
            "F406", "F407",
        )
        findings = {item.code: item.span for item in file.diagnostics}
        self.assertEqual(set(findings), {"F406", "F407", "PY001"})
        self.assertEqual(findings["F406"].start.line, 5)
        self.assertEqual(findings["F407"].start.byte_column, 23)
        self.assertEqual(findings["F407"].end.byte_column, len("from __future__ import α as alias".encode()))

    def test_future_and_wildcard_scope_controls(self):
        source = (
            "from __future__ import annotations as hint\n"
            "from .__future__ import future_feature\n"
            "if enabled:\n    from package import *\n"
        )
        file = lint_source(source, "F404", "F406", "F407")
        try:
            compile(source, "<fixture>", "exec", dont_inherit=True)
        except SyntaxError:
            expected = ["PY001"]
        else:
            expected = []
        self.assertEqual([item.code for item in file.diagnostics], expected)

    def test_guarded_loop_imports_require_the_same_region(self):
        file = lint_source(
            "if flag:\n    import thing\n    for thing in items:\n        pass\n"
            "if flag:\n    import optional\n    if inner:\n        for optional in items:\n            pass\n"
            "try:\n    import resource\nexcept ImportError:\n    for unrelated in items:\n        pass\n"
            "else:\n    for resource in items:\n        pass\n",
            "F402",
        )
        self.assertEqual([d.span.start.line for d in file.diagnostics], [3, 16])

    def test_import_shadowing_covers_directives_and_private_name_context(self):
        file = lint_source(
            "def f():\n    global name\n    from pkg import name\n"
            "    for name in items:\n        pass\n"
            "class C:\n    import pkg as __name\n    for __name in items:\n        pass\n"
            "    def method(self):\n        for __name in items:\n            pass\n",
            "F402",
        )
        self.assertEqual([item.span.start.line for item in file.diagnostics], [4, 8])

    def test_continued_wildcard_noqa_keeps_required_syntax_finding(self):
        file = lint_source(
            "def f():\n    from library import \\\n        *  # noqa: F406\n",
            "F406",
        )
        self.assertEqual([item.code for item in file.diagnostics], ["PY001"])
