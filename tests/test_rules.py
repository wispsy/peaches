import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from peaches import Finding, Rule, RuleError, lint


class RuleTests(unittest.TestCase):
    def test_order_and_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "target.py"
            source.write_text("raise RuntimeError('target must stay inert')\n")

            def evaluate(context):
                yield Finding(context.span(context.tree.body[0]), "test")

            error = Rule("TEAM001", evaluate, requires={"tree"})
            warning = Rule("TEAM002", evaluate, severity="warning", requires={"tree"})
            report = lint(source, rules=[warning, error])
            self.assertFalse(report.passed)
            self.assertEqual(
                [item.code for item in report.files[0].diagnostics],
                ["TEAM001", "TEAM002"],
            )
            self.assertTrue(lint(source, rules=[warning]).passed)
            with self.assertRaisesRegex(RuleError, r"TEAM003 failed .* must declare"):
                lint(source, rules=[Rule("TEAM003", evaluate)])
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                lint(source, rules=[error, error])

    def test_cli_imports_only_an_explicit_external_rule_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "target.py"
            source.write_text("raise RuntimeError('target must stay inert')\n")
            external = root / "team_rules"
            external.mkdir()
            (external / "__init__.py").write_text(
                "from peaches import Finding, Rule\n"
                "def evaluate(context):\n"
                "    yield Finding(context.span(context.tree.body[0]), 'test')\n"
                "example = Rule('TEAM001', evaluate, requires={'tree'})\n"
            )
            command = [
                sys.executable,
                "-m",
                "peaches",
                "lint",
                str(source),
                "--json",
                "--rule",
            ]
            env = os.environ.copy()
            env["PYTHONPATH"] = os.pathsep.join(
                item for item in (str(root), env.get("PYTHONPATH")) if item
            )
            outcome = subprocess.run(
                [*command, "team_rules:example"],
                env=env,
                capture_output=True,
                check=False,
                timeout=10,
            )
            self.assertEqual(outcome.returncode, 1, outcome.stderr)
            payload = json.loads(outcome.stdout)
            self.assertEqual(payload["schema"], 2)
            self.assertEqual(payload["files"][0]["diagnostics"][0]["code"], "TEAM001")
            failed = subprocess.run(
                [*command, "team_rules:missing"],
                env=env,
                capture_output=True,
                check=False,
                timeout=10,
            )
            self.assertEqual(failed.returncode, 2)
            self.assertIn(b"Could not load rule team_rules:missing", failed.stderr)
