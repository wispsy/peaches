import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from peaches import check


class CheckerTests(unittest.TestCase):
    def test_project_collects_imports_and_syntax_without_executing_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            safe = project / "valid.py"
            safe.write_text(
                "raise RuntimeError('unused')\nfrom .helpers import runner\n"
            )
            bad = project / "invalid.pyi"
            bad.write_text("return 1\n")
            hidden = project / ".venv"
            hidden.mkdir()
            (hidden / "ignore.py").write_text("bad syntax")
            result = check([project, safe])
            self.assertFalse(result.passed)
            self.assertEqual(len(result.files), 2)
            self.assertEqual(result.files[0].diagnostics[0].code, "PY001")
            self.assertEqual(result.files[1].imports[0].names[0].name, "runner")

    def test_json_cli(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "é.py"
            source.write_text("import math\n", encoding="utf-8")
            command = [
                sys.executable,
                "-m",
                "peaches",
                "inspect",
                "--json",
                str(source),
            ]
            result = subprocess.run(
                command, capture_output=True, check=True, timeout=10
            )
            payload = json.loads(result.stdout)
            self.assertTrue(payload["passed"])
            self.assertEqual(
                payload["files"][0]["imports"][0]["names"][0]["name"], "math"
            )
