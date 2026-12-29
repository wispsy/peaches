import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from peaches.checker import check
from peaches.rules import lint


class ProjectTomlTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.config = self.root / "peaches.toml"
        self.config.write_text('[tool.peaches.lint]\nselect = ["RUF200"]\n', encoding="utf-8")

    def test_recursive_selection_and_multibyte_crlf_coordinates(self):
        malformed = self.root / "workspace" / "pyproject.toml"
        malformed.parent.mkdir()
        malformed.write_bytes('a = 1\r\n"café" = [1 2]\r\n'.encode())
        (self.root / "pyproject.toml").write_text("[tool.example]\n", encoding="utf-8")
        (self.root / "unrelated.toml").write_text("[bad\n", encoding="utf-8")
        source = self.root / "example.py"
        source.write_text("import os\n", encoding="utf-8")

        report = lint(self.root, config=self.config)
        self.assertEqual(
            [Path(item.path) for item in report.files],
            [source, self.root / "pyproject.toml", malformed],
        )
        (diagnostic,) = report.files[-1].diagnostics
        self.assertEqual(diagnostic.code, "RUF200")
        self.assertEqual(diagnostic.span.start.line, 2)
        self.assertEqual(diagnostic.span.start.byte_column, len('"café" = [1 '.encode()))
        self.assertEqual(diagnostic.span.start.byte_offset, len('a = 1\r\n"café" = [1 '.encode()))
        self.assertFalse(report.passed)
        self.assertEqual([Path(item.path) for item in check(self.root, config=self.config).files], [source])

    def test_severity_excludes_and_required_syntax_are_independent(self):
        invalid = self.root / "pyproject.toml"
        invalid.write_text("value =", encoding="utf-8")
        with self.config.open("a", encoding="utf-8") as config:
            config.write('severity = {RUF200 = "warning"}\n')
            config.write('[tool.peaches.lint.per-file-ignores]\n"project/pyproject.toml" = ["RUF200"]\n')
        nested = self.root / "project" / "pyproject.toml"
        nested.parent.mkdir()
        nested.write_text("[bad\n", encoding="utf-8")
        report = lint(self.root, config=self.config)
        self.assertTrue(report.passed)
        files = {Path(file.path): file for file in report.files}
        self.assertEqual(files[invalid].diagnostics[0].span.start.byte_column, 7)
        self.assertEqual(files[invalid].diagnostics[0].severity, "warning")
        self.assertFalse(files[nested].diagnostics)

    def test_invalid_utf8_is_a_finding_and_invalid_active_config_is_an_error(self):
        invalid = self.root / "pyproject.toml"
        invalid.write_bytes(b'# title\r\ntext = "\xff"\n')
        command = [sys.executable, "-I", "-m", "peaches", "lint", "--rule", "RUF200", "--json", invalid.name]
        options = {"cwd": self.root, "capture_output": True, "env": dict(os.environ, PYTHONUTF8="1"), "timeout": 30}
        result = subprocess.run(command, **options)
        self.assertEqual(result.returncode, 2)
        result = subprocess.run([*command, "--config", str(self.config)], **options)
        self.assertEqual(result.returncode, 1, result.stderr)
        (diagnostic,) = json.loads(result.stdout)["files"][0]["diagnostics"]
        self.assertEqual(diagnostic["code"], "RUF200")
        self.assertEqual(diagnostic["span"]["start"], {"line": 2, "byte_column": 8, "byte_offset": 17})
