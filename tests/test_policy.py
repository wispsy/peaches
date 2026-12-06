import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from peaches import ArchitecturePolicy, Boundary, check_architecture


class PolicyTests(unittest.TestCase):
    def test_boundary_cycle_related_locations_and_advisory_cli(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "example"
            package.mkdir()
            (package / "a.py").write_text("if True:\n    from . import b\n")
            (package / "b.py").write_text("from . import c\n")
            (package / "c.py").write_text("from . import a\n")
            (package / "ab.py").write_text("from . import b\n")
            config = root / "pyproject.toml"
            config.write_text(
                "[tool.peaches.architecture]\n"
                "[[tool.peaches.architecture.deny]]\n"
                'from = "example.a"\nto = "example.b"\n'
            )
            report = check_architecture(config=config)
            findings = [item for file in report.files for item in file.diagnostics]
            boundary, cycle = findings
            self.assertTrue(report.passed)
            self.assertEqual(boundary.code, "PCH301")
            self.assertEqual(boundary.span.start.line, 2)
            self.assertEqual(cycle.code, "PCH302")
            self.assertEqual(
                cycle.evidence, ("example.a", "example.b", "example.c", "example.a")
            )
            self.assertEqual(
                [Path(item.path).name for item in cycle.related], ["b.py", "c.py"]
            )
            policy = ArchitecturePolicy(
                (Boundary("example.a", "example.b"),), severity="error"
            )
            self.assertFalse(check_architecture(config=config, policy=policy).passed)
            conditional = ArchitecturePolicy(policy.deny, include_conditional=False)
            clean = check_architecture(config=config, policy=conditional)
            self.assertFalse(any(file.diagnostics for file in clean.files))
            outcome = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "peaches",
                    "arch",
                    "--config",
                    str(config),
                    "--json",
                ],
                capture_output=True,
                check=False,
                timeout=10,
            )
            self.assertEqual(outcome.returncode, 0, outcome.stderr)
            self.assertEqual(
                json.loads(outcome.stdout), json.loads(json.dumps(report.to_dict()))
            )
