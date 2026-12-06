import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "docs"


class ReportTests(unittest.TestCase):
    def test_advice_fixture_matches_api_and_cli(self):
        from peaches import advise

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "loop.py").write_bytes(b"for i in [n for n in items]: pass\n")
            command = [sys.executable, "-m", "peaches", "advise"]

            def run(*args):
                return subprocess.run(
                    [*command, *args], cwd=root, capture_output=True, timeout=10
                )

            expected = json.loads((FIXTURES / "advice-v1.json").read_bytes())
            for flag in (("--json",), ("--json-schema", "1")):
                result = run(*flag, "loop.py")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), expected)
            report = advise(root / "loop.py")
            payload = json.loads(json.dumps(report.to_dict()))
            payload["files"][0]["path"] = "loop.py"
            self.assertEqual(payload, expected)
            with self.assertRaisesRegex(ValueError, "Unsupported advice report schema"):
                report.to_dict(schema=2)

            text = run("loop.py")
            self.assertEqual(text.returncode, 0, text.stderr)
            for message in (
                b"loop.py:1:10: PCH201",
                b"Evidence (established)",
                b"Advantage (inferred)",
                b"Disadvantage (unknown)",
                b"Recommendation",
                b"Skipping unconsumed work",
            ):
                self.assertIn(message, text.stdout)

            (root / "invalid.py").write_bytes(b"return 1\n")
            errors = run("--json", "loop.py", "invalid.py")
            self.assertEqual(errors.returncode, 1, errors.stderr)
            payload = json.loads(errors.stdout)
            self.assertFalse(payload["passed"])
            self.assertEqual(payload["files"][0]["diagnostics"][0]["code"], "PY001")
            self.assertEqual(payload["files"][1]["assessments"][0]["code"], "PCH201")
            self.assertEqual(run("--json", "missing.py").returncode, 2)
            self.assertEqual(run("--json-schema", "2", "loop.py").returncode, 2)

    def test_report_fixtures_and_exit_status(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "a.pyi").touch()
            source = root / "b.py"
            source.write_text("é = 0; return 1\n", encoding="utf-8")
            command = [sys.executable, "-m", "peaches", "check"]
            for schema, flag in ((1, ["--json"]), (2, ["--json-schema", "2"])):
                result = subprocess.run(
                    [*command, *flag, "b.py", "a.pyi"],
                    cwd=root,
                    capture_output=True,
                    check=False,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 1, result.stderr)
                expected = json.loads(
                    (FIXTURES / f"report-v{schema}.json").read_bytes()
                )
                self.assertEqual(json.loads(result.stdout), expected)
            source.unlink()
            missing = subprocess.run(
                [*command, "--json", "b.py"],
                cwd=root,
                capture_output=True,
                check=False,
                timeout=10,
            )
            self.assertEqual(missing.returncode, 2)
            self.assertFalse(missing.stdout)
