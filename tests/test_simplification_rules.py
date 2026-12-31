import tempfile
import unittest
from pathlib import Path

from peaches import lint
from peaches.simplification_rules import SIMPLIFICATION_RULES


class SimplificationRuleTests(unittest.TestCase):
    def findings(self, source, name="sample.py"):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / name
            path.write_bytes(source.encode("utf-8"))
            file, = lint(path, isolated=True, rules=SIMPLIFICATION_RULES).files
        return [(item.code, item.span.start.line, item.edits) for item in file.diagnostics]

    def test_double_negation_reports_only_direct_truth_tests(self):
        self.assertEqual(self.findings(
            "if not not value: process()\n"
            "while not (not next_item()): process()\n"
            "assert not not ready\n"
            "result = left if not not ready else right\n"
            "items = [item for item in source if not not item]\n"
            "match value:\n    case _ if not not ready: process()\n"
            "flag = not not value\n"
            "if not (not ready and waiting): process()\n"
            "if not not ready: process()  # noqa: SIM208\n"
        ), [("SIM208", line, ()) for line in (1, 2, 3, 4, 5, 7)])

    def test_boolean_coercion_requires_literal_booleans_in_order(self):
        self.assertEqual(self.findings(
            "value = True if check() else False\n"
            "number = 1 if check() else 0\n"
            "same = True if check() else True\n"
            "def custom(bool):\n    return True if value else False\n"
            "ignored = True if check() else False  # noqa: SIM210\n"
        ), [("SIM210", 1, ()), ("SIM210", 5, ())])

    def test_inverted_boolean_conditionals_in_stubs(self):
        self.assertEqual(self.findings(
            "flag = False if check() else True\n"
            "number = False if check() else 1\n"
            "same = False if check() else False\n"
            "ignored = False if check() else True  # noqa: SIM211\n",
            "sample.pyi",
        ), [("SIM211", 1, ())])

    def test_isinstance_calls_require_adjacent_resolved_checks_of_the_same_name(self):
        self.assertEqual(self.findings(
            "import builtins as basic\n"
            "from builtins import isinstance as check\n"
            "same = gate or basic.isinstance(café, str) or check(café, (bytes, int))\n"
            "diff = isinstance(left, str) or isinstance(right, str)\n"
            "spread = check(item, str) or gate or check(item, bytes)\n"
            "both = check(item, str) and check(item, bytes)\n"
            "effect = check(fetch(), str) or check(fetch(), bytes)\n"
            "type_effect = check(item, choose()) or check(item, bytes)\n"
            "spread_args = check(item, *types) or check(item, bytes)\n"
            "def wrapper(check):\n"
            "    return check(item, str) or check(item, bytes)\n"
            "ignored = check(item, str) or check(item, bytes)  # noqa: SIM101\n"
        ), [("SIM101", 3, ())])

    def test_nested_if_requires_a_single_nested_branch_without_else(self):
        self.assertEqual(self.findings(
            "if outer:\n"
            "    if inner: work()\n"
            "if first:\n"
            "    if second: work()\n"
            "    else: retry()\n"
            "if first:\n"
            "    if second: work()\n"
            "else: retry()\n"
            "if first:\n"
            "    setup()\n"
            "    if second: work()\n"
            "if outer:  # noqa: SIM102\n"
            "    if inner: work()\n"
        ), [("SIM102", 1, ())])

    def test_boolean_returns_require_opposite_literals_and_an_adjacent_fallback(self):
        self.assertEqual(self.findings(
            "def explicit():\n"
            "    if check(): return True\n"
            "    else: return False\n"
            "async def implicit():\n"
            "    if await check(): return False\n"
            "    return True\n"
            "def same():\n"
            "    if ready: return True\n"
            "    return True\n"
            "def numeric():\n"
            "    if ready: return 1\n"
            "    return False\n"
            "def side_effect():\n"
            "    if ready: return True\n"
            "    log()\n"
            "    return False\n"
            "def different_suite():\n"
            "    if active:\n"
            "        if ready: return True\n"
            "        wait()\n"
            "    return False\n"
        ), [("SIM103", 2, ()), ("SIM103", 5, ())])
