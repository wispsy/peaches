import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from peaches._process import run_process


class ProcessTests(unittest.TestCase):
    def run_child(self, code, *, timeout=10, on_poll=None):
        with tempfile.TemporaryDirectory() as directory:
            cwd = Path(directory)
            with (
                (cwd / "stdout").open("w+b") as stdout,
                (cwd / "stderr").open("w+b") as stderr,
            ):
                result = run_process(
                    [sys.executable, "-I", "-c", code],
                    cwd=cwd,
                    stdout=stdout,
                    stderr=stderr,
                    timeout=timeout,
                    on_poll=on_poll,
                )
                stdout.seek(0)
                stderr.seek(0)
                return result, stdout.read(), stderr.read()

    def test_separates_output_and_keeps_child_status(self):
        result, stdout, stderr = self.run_child(
            "import sys; assert not sys.stdin.read(); print('out'); "
            "print('err', file=sys.stderr); sys.exit(7)"
        )
        self.assertEqual(result.returncode, 7)
        self.assertFalse(result.timed_out)
        self.assertEqual(stdout.splitlines(), [b"out"])
        self.assertEqual(stderr.splitlines(), [b"err"])

    def test_worker_is_direct_child_and_preserves_virtual_environment(self):
        result, stdout, stderr = self.run_child(
            "import json, os, sys; print(json.dumps([os.getppid(), sys.prefix, sys.executable]))"
        )
        self.assertEqual(result.returncode, 0, stderr)
        parent_pid, prefix, executable = json.loads(stdout)
        self.assertEqual(parent_pid, os.getpid())
        self.assertEqual(Path(prefix), Path(sys.prefix))
        self.assertEqual(Path(executable), Path(sys.executable))

    def test_timeout_keeps_flushed_output_and_reaps_child(self):
        polls = []
        result, stdout, _ = self.run_child(
            "import time; print('started', flush=True); time.sleep(20)",
            timeout=1.5,
            on_poll=lambda: polls.append(True),
        )
        self.assertTrue(result.timed_out)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(stdout.splitlines(), [b"started"])
        self.assertGreater(len(polls), 1)

    def test_poll_error_stops_and_reaps_child(self):
        def fail():
            raise RuntimeError("callback failed")

        with self.assertRaisesRegex(RuntimeError, "callback failed"):
            self.run_child("import time; time.sleep(20)", on_poll=fail)

    def test_rejects_invalid_timeouts_before_start(self):
        for timeout in (0, -1, float("nan"), float("inf")):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                self.run_child(
                    "raise RuntimeError('unexpected start')", timeout=timeout
                )
