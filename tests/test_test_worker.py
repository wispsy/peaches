import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from textwrap import dedent


class WorkerTests(unittest.TestCase):
    def run_worker(self, source, **options):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root / "specs"
            directory.mkdir()
            (directory / "test_sample.py").write_text(dedent(source), encoding="utf-8")
            request = root / "request.json"
            request.write_text(
                json.dumps({"directory": str(directory), **options}), encoding="utf-8"
            )
            events = root / "events.jsonl"
            run = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-u",
                    "-m",
                    "peaches.testing.worker",
                    str(request),
                    str(events),
                ],
                cwd=root,
                capture_output=True,
                check=False,
                timeout=15,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            return [
                json.loads(line) for line in events.read_bytes().splitlines()
            ], run.stdout.splitlines()

    def test_selection_preserves_fixture_order_and_captures_test_output(self):
        events, output = self.run_worker(
            """
            import unittest

            def setUpModule(): print('module setup')
            def tearDownModule(): print('module teardown')

            class Checks(unittest.TestCase):
                @classmethod
                def setUpClass(cls): print('class setup')

                @classmethod
                def tearDownClass(cls): print('class teardown')

                def test_a(self): print('a')
                def test_b(self): self.fail('excluded')
                def test_c(self): print('c')
            """,
            select=["*.test_a", "*.test_c"],
        )
        self.assertEqual(
            output,
            [
                b"module setup",
                b"class setup",
                b"a",
                b"c",
                b"class teardown",
                b"module teardown",
            ],
        )
        self.assertEqual(
            [event["test_id"] for event in events if event["kind"] == "discovered"],
            ["test_sample.Checks.test_a", "test_sample.Checks.test_c"],
        )
        self.assertEqual(
            [event["kind"] for event in events],
            [
                "run_started",
                "discovered",
                "discovered",
                "test_started",
                "test_finished",
                "test_started",
                "test_finished",
                "run_finished",
            ],
        )

    def test_records_unittest_outcomes_and_fixture_and_subtest_details(self):
        events, _ = self.run_worker(
            """
            import unittest

            class FailedSetup(unittest.TestCase):
                @classmethod
                def setUpClass(cls): raise RuntimeError('fixture failure')

                def test_unrun(self): self.fail('unreachable')

            class Outcomes(unittest.TestCase):
                def test_error(self): raise RuntimeError('error')

                @unittest.expectedFailure
                def test_expected(self): self.fail('expected')

                def test_failure(self): self.fail('failure')

                @unittest.skip('skip reason')
                def test_skipped(self): pass

                def test_subtests(self):
                    with self.subTest(check='pass'): pass
                    with self.subTest(check='failure'): self.fail('subtest failure')
                    with self.subTest(check='error'): raise RuntimeError('subtest error')
                    with self.subTest(check='skip'): self.skipTest('subtest skip')

                def test_subtests_all_skipped(self):
                    with self.subTest(check='skip'): self.skipTest('subtest skip')

                def test_success(self): pass

                @unittest.expectedFailure
                def test_unexpected(self): pass
            """
        )
        results = {
            event["test_id"].rsplit(".", 1)[-1]: event["outcome"]
            for event in events
            if event["kind"] == "test_finished"
        }
        self.assertEqual(
            results,
            {
                "test_error": "error",
                "test_expected": "expected_failure",
                "test_failure": "failure",
                "test_skipped": "skipped",
                "test_subtests": "error",
                "test_subtests_all_skipped": "skipped",
                "test_success": "passed",
                "test_unexpected": "unexpected_success",
            },
        )
        (fixture,) = [event for event in events if event["kind"] == "fixture_finished"]
        self.assertEqual(fixture["outcome"], "error")
        self.assertIn("fixture failure", fixture["detail"])
        self.assertEqual(
            [
                event["outcome"]
                for event in events
                if event["kind"] == "subtest_finished"
            ],
            ["passed", "failure", "error", "skipped", "skipped"],
        )

    def test_listing_avoids_test_bodies_and_discovery_errors_survive_selection(self):
        events, output = self.run_worker(
            """
            import unittest

            class Example(unittest.TestCase):
                def test_one(self): print('body ran')
            """,
            list_only=True,
        )
        self.assertFalse(output)
        self.assertEqual(
            [event["kind"] for event in events],
            ["run_started", "discovered", "run_finished"],
        )
        events, _ = self.run_worker(
            "raise RuntimeError('broken import')", select=["*.not_found"]
        )
        self.assertEqual(
            [event["kind"] for event in events],
            ["run_started", "run_error", "run_finished"],
        )
        self.assertIn("broken import", events[1]["detail"])
