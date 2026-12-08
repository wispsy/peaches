"""Exercise configured verification through the public API and CLI."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from peaches import verify
from peaches.analysis import analyse_source


class VerificationTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.source = self.root / "src"
        self.source.mkdir()
        self.config = self.root / "pyproject.toml"

    def configure(self, tables):
        self.config.write_text(
            '[tool.peaches]\nsource-roots = ["src"]\n' + tables, encoding="utf-8"
        )

    def command(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "peaches", "verify", "--config", str(self.config), *args],
            text=True,
            capture_output=True,
            check=False,
        )

    def test_static_stages_share_source_analysis_and_keep_findings(self):
        (self.source / "a.py").write_text("import b\nmissing()\n", encoding="utf-8")
        (self.source / "b.py").write_text("", encoding="utf-8")
        self.configure("""
[tool.peaches.verify]
lint = "wispsy-core-v1"
architecture = true
advice = true
[tool.peaches.architecture]
severity = "error"
deny = [{from = "a", to = "b"}]
""")
        with patch("peaches.analysis.analyse_source", wraps=analyse_source) as analyse:
            report = verify(config=self.config)
        self.assertEqual(analyse.call_count, 2)
        self.assertFalse(report.passed)
        self.assertEqual(
            [(stage.name, stage.outcome) for stage in report.stages],
            [("syntax", "passed"), ("lint", "failed"),
             ("architecture", "failed"), ("advice", "advisory")],
        )
        for stage, expected in zip(report.stages[1:3], ("F821", "PCH301")):
            codes = {
                diagnostic["code"]
                for file in stage.evidence["files"]
                for diagnostic in file["diagnostics"]
            }
            self.assertIn(expected, codes)
        result = self.command("--json")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(json.loads(result.stdout)["schema"], 1)
        self.assertIn("PCH301", self.command().stdout)

    def test_advice_is_opt_in_and_advisory(self):
        (self.source / "module.py").write_text(
            "for value in [x for x in range(3)]:\n    print(value)\n",
            encoding="utf-8",
        )
        self.configure("")
        self.assertEqual([stage.name for stage in verify(config=self.config).stages], ["syntax"])
        self.configure("[tool.peaches.verify]\nsyntax = false\nadvice = true\n")
        report = verify(config=self.config)
        self.assertTrue(report.passed)
        self.assertEqual(report.stages[0].evidence["files"][0]["assessments"][0]["code"], "PCH201")

    def test_invalid_configuration_is_rejected_before_analysis(self):
        for setting in ('syntax = "yes"', 'lint = ""', 'unexpected = true', 'syntax = false'):
            with self.subTest(setting=setting):
                self.configure(f"[tool.peaches.verify]\n{setting}\n")
                with patch("peaches.analysis.analyse_source") as analyse:
                    with self.assertRaises(ValueError):
                        verify(config=self.config)
                    analyse.assert_not_called()
                self.assertEqual(self.command().returncode, 2)

    def test_empty_source_selection_is_rejected(self):
        self.configure("")
        with self.assertRaisesRegex(ValueError, "no Python files"):
            verify(config=self.config)
