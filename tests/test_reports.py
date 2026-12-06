import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "docs"


class ReportTests(unittest.TestCase):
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
