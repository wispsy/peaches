import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from peaches import BUILTIN_RULES, lint


class BuiltinTests(unittest.TestCase):
    def test_token_and_scope_findings_match_cli_selection(self):
        with tempfile.TemporaryDirectory() as temporary:
            file = Path(temporary) / "target.py"
            file.write_bytes(
                "é = 1  \r\n"
                "  \r\n"
                'message = """first  \r\nsecond  \r\n"""\r\n'
                "global module_name\r\n"
                "class Example:\r\n"
                "    global class_name\r\n"
                "    def function(self):\r\n"
                "        global nested_name\r\n"
                "        nested_name = 2\r\n".encode()
            )
            report = lint(file, rules=BUILTIN_RULES)
            whitespace, declaration = report.files[0].diagnostics
            self.assertEqual((whitespace.code, declaration.code), ("PCH001", "PCH101"))
            self.assertEqual(whitespace.span.start.byte_column, 6)
            self.assertEqual(whitespace.edits[0].expected, "  ")
            self.assertEqual(declaration.span.start.line, 10)
            self.assertEqual(declaration.evidence, ("nested_name",))
            command = [sys.executable, "-m", "peaches", "lint", str(file), "--json"]
            actual = subprocess.run(
                command, capture_output=True, check=False, timeout=10
            )
            self.assertEqual(actual.returncode, 1, actual.stderr)
            self.assertEqual(
                json.loads(actual.stdout), json.loads(json.dumps(report.to_dict()))
            )
            selected = subprocess.run(
                [*command, "--rule", "PCH101"],
                capture_output=True,
                check=False,
                timeout=10,
            )
            findings = json.loads(selected.stdout)["files"][0]["diagnostics"]
            self.assertEqual([finding["code"] for finding in findings], ["PCH101"])
