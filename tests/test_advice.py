import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from peaches import Certainty, advise, lint
from peaches.analysis import analyse_source


class AdviceTests(unittest.TestCase):
    def test_reports_direct_list_iterables_in_source_order(self):
        source = """\
raise RuntimeError("source must stay inert")
def outer(lines):
    for entrée in [parse(line) for line in lines]:
        for word in [word for word in entrée]:
            consume(word)
for item in [n for n in range(10)]:
    if item:
        break
"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "loop.py")
            path.write_text(source, encoding="utf-8")
            with patch(
                "peaches.analysis.analyse_source", wraps=analyse_source
            ) as parse:
                report = advise(path)
                parse.assert_called_once()
            self.assertFalse(lint(path).files[0].diagnostics)

        self.assertTrue(report.passed)
        first, nested, last = report.files[0].assessments
        self.assertEqual(
            [item.observation.span.start.line for item in (first, nested, last)],
            [3, 4, 6],
        )
        self.assertEqual(first.code, "PCH201")
        prefix = "    for entrée in "
        self.assertEqual(first.observation.span.start.byte_column, len(prefix.encode()))
        self.assertEqual(first.consequences[0].certainty, Certainty.ESTABLISHED)
        (alternative,) = first.alternatives
        self.assertEqual(alternative.advantages[0].certainty, Certainty.INFERRED)
        self.assertEqual(alternative.disadvantages[0].certainty, Certainty.UNKNOWN)
        self.assertFalse(alternative.edits)
        self.assertEqual(first.recommendation.when, alternative.preconditions)

    def test_skips_non_candidates_and_shares_discovery_and_errors(self):
        source = """\
async def transform(source):
    for value in [value async for value in source]: pass
    for value in [await compute(value) for value in ()]: pass
    for value in (value for value in ()): pass
    for value in [1, 2]: pass
    values = [value for value in ()]
    for value in values: pass
"""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "negative.py").write_text(source, encoding="utf-8")
            (root / "excluded.py").write_text(
                "for x in [y for y in z]: pass\n", encoding="utf-8"
            )
            (root / "invalid.py").write_bytes(b"return 1\n")
            config = root / "pyproject.toml"
            config.write_text(
                '[tool.peaches]\nexclude = ["excluded.py"]\n', encoding="utf-8"
            )
            report = advise(config=config)

        self.assertFalse(report.passed)
        invalid, negative = report.files
        self.assertTrue(invalid.path.endswith("/invalid.py"))
        self.assertEqual(invalid.diagnostics[0].code, "PY001")
        self.assertFalse(invalid.assessments)
        self.assertTrue(negative.path.endswith("/negative.py"))
        self.assertFalse(negative.assessments)
        self.assertFalse(negative.diagnostics)
