import runpy
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "qualify_impact.py"
select = runpy.run_path(str(SCRIPT))["select"]


class QualificationTests(unittest.TestCase):
    def test_advice_selection_includes_invariants_and_dependents(self):
        result = select(["src/peaches/advice.py", "docs/reasoning.md"], "batch")
        self.assertEqual(result["effective"], "batch")
        self.assertEqual(result["groups"], ["advice", "invariant"])
        self.assertIn("test_advice.*", result["selectors"])
        self.assertIn("test_checker.*", result["selectors"])
        self.assertIn("test_reports.*", result["selectors"])
        self.assertIn("test_verification.*", result["selectors"])

    def test_shared_unmapped_and_checkpoint_changes_run_all_tests(self):
        for path in ("src/peaches/bindings.py", "src/peaches/analysis.py",
                     "src/peaches/testing/worker.py", "src/peaches/coverage.py",
                     "src/peaches/unknown.py", "uv.lock"):
            with self.subTest(path=path):
                result = select(["docs/reasoning.md", path], "task")
                self.assertEqual(result["effective"], "all")
                self.assertIn(path, result["fallback_paths"])
                self.assertEqual(result["selectors"], [])
        self.assertEqual(select(["docs/reasoning.md"], "checkpoint")["effective"], "all")
        self.assertEqual(select([], "batch")["effective"], "all")
