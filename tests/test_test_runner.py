import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from textwrap import dedent
from unittest.mock import patch

from peaches._process import ProcessResult
from peaches.testing import run_tests


class RunnerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.directory = self.root / "tests"
        self.directory.mkdir()

    def source(self, text, name="test_sample.py"):
        (self.directory / name).write_text(dedent(text), encoding="utf-8")

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, "-I", "-m", "peaches", "test", *args],
            cwd=self.root,
            capture_output=True,
            check=False,
            timeout=18,
        )

    def test_api_streams_before_worker_can_finish_and_caps_captured_output(self):
        self.source(
            """
            import sys
            import time
            import unittest
            from pathlib import Path

            class Check(unittest.TestCase):
                def test_gate(self):
                    gate = Path(__file__).with_name('gate')
                    while not gate.exists(): time.sleep(0.01)
                    print('x' * 64)
                    print('stderr value', file=sys.stderr)
            """
        )
        seen = []

        def receive(event):
            seen.append(event)
            if event.kind == "test_started":
                (self.directory / "gate").touch()

        with patch("peaches.testing.runner._OUTPUT_LIMIT", 32):
            report = run_tests(self.directory, on_event=receive, timeout=8)
        self.assertTrue(report.passed, report.problem)
        self.assertEqual(tuple(seen), report.events)
        self.assertEqual(report.test_ids, ("test_sample.Check.test_gate",))
        self.assertEqual(report.counts["passed"], 1)
        self.assertEqual(report.stdout, "x" * 32)
        self.assertTrue(report.stdout_truncated)
        self.assertEqual(report.stderr.splitlines(), ["stderr value"])
        self.assertFalse(report.stderr_truncated)

    def test_lists_package_tests_from_explicit_import_root(self):
        (self.directory / "__init__.py").touch()
        (self.directory / "values.py").write_text("VALUE = 1\n", encoding="utf-8")
        self.source(
            """
            import unittest
            from .values import VALUE

            class Check(unittest.TestCase):
                def test_one(self): self.fail('body must stay idle while listing')
                def test_two(self): self.fail('selection should omit this case')
            """,
            "spec_sample.py",
        )
        report = run_tests(
            self.directory,
            pattern="spec_*.py",
            top_level_directory=self.root,
            select="*.test_one",
            list_only=True,
        )
        self.assertTrue(report.passed, report.problem)
        self.assertEqual(report.test_ids, ("tests.spec_sample.Check.test_one",))
        self.assertEqual(sum(report.counts.values()), 0)

    def test_cli_json_and_event_stream_keep_target_output_separate(self):
        self.source(
            """
            import sys
            import unittest

            class Check(unittest.TestCase):
                def test_bad(self):
                    print('target stdout')
                    print('target stderr', file=sys.stderr)
                    self.fail('failed assertion')
            """
        )
        completed = self.cli("--json")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        self.assertEqual(completed.stderr, b"")
        report = json.loads(completed.stdout)
        self.assertEqual(report["schema"], 1)
        self.assertEqual(report["counts"]["failure"], 1)
        self.assertEqual(report["stdout"].splitlines(), ["target stdout"])
        self.assertEqual(report["stderr"].splitlines(), ["target stderr"])
        completed = self.cli("--events")
        self.assertEqual(completed.returncode, 1, completed.stderr)
        self.assertEqual(completed.stderr, b"")
        lines = [json.loads(line) for line in completed.stdout.splitlines()]
        self.assertEqual(
            [event["kind"] for event in lines],
            [
                "run_started",
                "discovered",
                "test_started",
                "test_finished",
                "run_finished",
                "report",
            ],
        )
        self.assertTrue(all(event["schema"] == 1 for event in lines))
        self.assertEqual(lines[-1]["counts"], report["counts"])
        self.assertNotIn("events", lines[-1])
        self.assertIn("failed assertion", lines[3]["detail"])

    def test_reports_crash_timeout_and_empty_selection(self):
        self.source(
            """
            import os
            import time
            import unittest

            class Check(unittest.TestCase):
                def test_crash(self): os._exit(0)
                def test_sleep(self):
                    print('before timeout')
                    time.sleep(20)
            """
        )
        crashed = run_tests(self.directory, select="*.test_crash")
        self.assertEqual(crashed.exit_code, 2)
        self.assertIn("without a completion event", crashed.problem)
        timed_out = run_tests(self.directory, select="*.test_sleep", timeout=1.5)
        self.assertTrue(timed_out.timed_out)
        self.assertEqual(timed_out.exit_code, 2)
        self.assertEqual(timed_out.stdout.splitlines(), ["before timeout"])
        self.assertEqual(timed_out.events[-1].kind, "test_started")
        completed = self.cli("--select", "missing", "--json")
        self.assertEqual(completed.returncode, 2, completed.stderr)
        self.assertIn("No tests matched", json.loads(completed.stdout)["problem"])

    def test_fixture_errors_fail_even_when_no_case_starts(self):
        self.source(
            """
            import unittest

            def setUpModule(): raise RuntimeError('broken fixture')

            class Check(unittest.TestCase):
                def test_one(self): pass
            """
        )
        report = run_tests(self.directory)
        self.assertEqual(report.exit_code, 1)
        self.assertEqual(sum(report.counts.values()), 0)
        fixture = next(
            event for event in report.events if event.kind == "fixture_finished"
        )
        self.assertIn("broken fixture", fixture.detail)
        self.assertEqual(report.blocked_test_ids, ("test_sample.Check.test_one",))

    def test_fixture_skip_accounts_for_each_unstarted_case(self):
        self.source(
            """
            import unittest

            class Check(unittest.TestCase):
                @classmethod
                def setUpClass(cls): raise unittest.SkipTest('fixture skipped')

                def test_one(self): self.fail('blocked')
                def test_two(self): self.fail('blocked')
            """
        )
        report = run_tests(self.directory)
        self.assertTrue(report.passed, report.problem)
        self.assertEqual(report.blocked_test_ids, report.test_ids)
        self.assertEqual(report.to_dict()["blocked_test_ids"], report.test_ids)
        self.assertEqual(sum(report.counts.values()), 0)

    def test_unittest_suite_that_omits_cases_cannot_pass(self):
        self.source(
            """
            import unittest

            class IgnoringSuite(unittest.TestSuite):
                def run(self, result): pass

            class Check(unittest.TestCase):
                def test_one(self): self.fail('must execute')

            def load_tests(loader, tests, pattern):
                return IgnoringSuite(tests)
            """
        )
        report = run_tests(self.directory)
        self.assertEqual(report.exit_code, 2)
        self.assertIn("did not account for 1 discovered tests", report.problem)
        self.assertIn("test_sample.Check.test_one", report.problem)

    def test_rejects_impossible_or_malformed_worker_events(self):
        def worker(command, *, on_poll, **_):
            Path(command[-1]).write_bytes(wire)
            on_poll()
            return ProcessResult(0)

        prefix = b'{"kind":"run_started"}\n{"kind":"discovered","test_id":"test"}\n'
        completion = b'{"kind":"run_finished"}\n'
        for wire, detail in (
            (prefix + prefix + completion, "Unexpected run_started"),
            (
                prefix
                + b'{"kind":"test_finished","test_id":"test","outcome":"passed"}\n'
                + completion,
                "Unexpected test_finished",
            ),
            (
                prefix + b'{"kind":"test_started","test_id":"test"}\n'
                b'{"kind":"test_finished","test_id":"test","outcome":"passed"}\n'
                + completion
                + b"{",
                "incomplete event",
            ),
            (prefix + b"not JSON\n" + completion, "invalid event"),
        ):
            with (
                self.subTest(detail=detail),
                patch("peaches.testing.runner.run_process", worker),
            ):
                report = run_tests(self.directory)
                self.assertEqual(report.exit_code, 2)
                self.assertIn(detail, report.problem)
