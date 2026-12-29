import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from peaches.builtins import LINT_PROFILES

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "qualify_evok_ruff.py"


class RuffInventoryTests(unittest.TestCase):
    def test_snapshot_reports_active_rule_coverage_without_running_ruff(self):
        result = subprocess.run(
            [
                sys.executable, "-I", str(SCRIPT),
                "--ruff", "unavailable-ruff", "--inventory", str(ROOT / "docs" / "evok-ruff-profile.json"),
            ],
            capture_output=True, check=True, text=True, timeout=30,
        )
        report = json.loads(result.stdout)
        direct = set(report["active_implemented_rules"])
        missing = set(report["active_missing_rules"])
        self.assertEqual(len(direct | missing | report["active_partial_rules"].keys()), 407)
        self.assertEqual(len(report["active_pyflakes_rules"]), 40)
        self.assertFalse(direct & missing)
        self.assertIn("F821", direct)
        async_rules = set(report["active_bounded_async_rules"])
        self.assertEqual(async_rules, {
            "ASYNC100", "ASYNC105", "ASYNC115", "ASYNC116", "ASYNC210", "ASYNC220",
            "ASYNC221", "ASYNC222", "ASYNC230", "ASYNC251",
        })
        self.assertLessEqual(async_rules, direct)
        for rules in LINT_PROFILES.values():
            self.assertTrue(async_rules.isdisjoint(rule.code for rule in rules))
        self.assertEqual(report["active_partial_rules"]["RUF200"], "RUF200")
        self.assertIn("E402", report["outside_active_policy"])
        self.assertIn("*.ipynb", report["reference_include"])
        self.assertIn("pyproject.toml", report["other_reference_files"])
        self.assertIn("src/evok/__init__.py", report["python_files"])

    def test_snapshot_preserves_partial_mappings_and_rejects_duplicate_rules(self):
        snapshot = {
            "reference": "ruff 0.17.6",
            "evok_revision": "fixture",
            "enabled_rules": ["W291", "E722", "RUF200"],
            "discovered_files": ["sample.pyi", "pyproject.toml"],
            "settings": {"file_resolver.include": ["*.pyi", "**/pyproject.toml"]},
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "snapshot.json"
            command = [sys.executable, "-I", str(SCRIPT), "--inventory", str(path)]
            path.write_text(json.dumps(snapshot), encoding="utf-8")
            result = subprocess.run(command, capture_output=True, text=True, check=True, timeout=30)
            report = json.loads(result.stdout)
            self.assertEqual(report["active_implemented_rules"], ["E722"])
            self.assertEqual(report["active_bounded_async_rules"], [])
            self.assertEqual(report["active_partial_rules"], {"W291": "PCH001", "RUF200": "RUF200"})
            self.assertEqual(report["active_missing_rules"], [])

            snapshot["enabled_rules"].append("E722")
            path.write_text(json.dumps(snapshot), encoding="utf-8")
            result = subprocess.run(command, capture_output=True, text=True, check=False, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Expected distinct enabled Ruff rule codes", result.stderr)
