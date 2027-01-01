import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "docs"


class ReportTests(unittest.TestCase):
    def test_lint_stdin_matches_file_reports_and_exit_status(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "pyproject.toml").write_text(
                '[tool.peaches]\nexclude = ["skip.pyi"]\nforce-exclude = true\n'
                '[tool.peaches.lint]\nselect = ["F821", "RUF200"]\nseverity = {F821 = "warning"}\n'
                '[tool.peaches.lint.per-file-target-version]\n"older.pyi" = "3.9"\n', encoding="utf-8",
            )
            command = [sys.executable, "-m", "peaches", "lint", "--json"]

            def run(*args, data=b""):
                return subprocess.run([*command, *args], cwd=root, input=data, capture_output=True, timeout=10)

            data = b'# coding: latin-1\r\n\xe9 = missing\r\n'
            (root / "buffer.pyi").write_bytes(data)
            file = run("buffer.pyi")
            streamed = run("-", "--stdin-filename", "buffer.pyi", data=data)
            self.assertEqual(streamed.returncode, 0, streamed.stderr)
            self.assertEqual(streamed.stdout, file.stdout)
            diagnostic, = json.loads(streamed.stdout)["files"][0]["diagnostics"]
            self.assertEqual(diagnostic["span"]["start"], {"line": 2, "byte_column": 5, "byte_offset": 24})
            self.assertEqual(diagnostic["severity"], "warning")

            syntax = run("-", "--stdin-filename", "older.pyi", data=b"match 1:\n    case 1: pass\n")
            self.assertEqual(syntax.returncode, 1, syntax.stderr)
            self.assertEqual(json.loads(syntax.stdout)["files"][0]["diagnostics"][0]["code"], "PY003")
            project = run("-", "--stdin-filename", "pyproject.toml", data=b"[bad\n")
            self.assertEqual(project.returncode, 1, project.stderr)
            self.assertEqual(json.loads(project.stdout)["files"][0]["diagnostics"][0]["code"], "RUF200")
            excluded = run("-", "--stdin-filename", "skip.pyi", data=b"return 1\n")
            self.assertEqual(excluded.returncode, 0, excluded.stderr)
            self.assertEqual(json.loads(excluded.stdout)["files"], [])
            empty = run("-")
            self.assertEqual(empty.returncode, 0, empty.stderr)
            self.assertEqual(json.loads(empty.stdout)["files"][0]["path"], "stdin.py")

            for args in (
                ("-", "buffer.pyi"), ("buffer.pyi", "--stdin-filename", "buffer.pyi"),
                *(("-", "--stdin-filename", name) for name in ("notes.md", "data.ipynb", "ruff.toml", ".ruff.toml")),
            ):
                result = run(*args)
                self.assertEqual(result.returncode, 2, args)
                self.assertFalse(result.stdout)
                self.assertTrue(result.stderr)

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

    def test_advice_preview_cli_outputs_diff_without_writing(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary, "example.py")
            original = b"total = sum([n for n in values])\r\n"
            path.write_bytes(original)

            def run(*flags):
                return subprocess.run(
                    [sys.executable, "-m", "peaches", "advise", *flags, str(path)],
                    capture_output=True, timeout=10, check=True,
                ).stdout

            text = run("--preview")
            self.assertIn(b"[conditional preview]", text)
            self.assertIn(b"+total = sum((n for n in values))", text)
            self.assertNotIn("previews", json.loads(run("--json")))
            preview, = json.loads(run("--preview", "--json"))["previews"]
            self.assertEqual(preview["code"], "PCH206")
            self.assertIsNone(preview["problem"])
            self.assertIn("+total = sum((n for n in values))", preview["diff"])
            self.assertEqual(path.read_bytes(), original)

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
