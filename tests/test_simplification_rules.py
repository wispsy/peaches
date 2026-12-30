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
