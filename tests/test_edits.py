import codecs
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from parse_py3 import Position, Span

from peaches import EditError, Finding, Rule, SourceEdit, plan_edits, preview_fixes


def span(start, end):
    return Span(Position(1, start, start), Position(1, end, end))


class EditTests(unittest.TestCase):
    def test_rule_fix_cannot_add_an_inline_suppression(self):
        def rule(context):
            point = context.position(1, 5)
            location = Span(point, point)
            edit = SourceEdit(location, "  # peaches: ignore[TEAM001]", "", "safe")
            yield Finding(location, "Example", edits=(edit,))

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source.py"
            path.write_text("x = 1\n")
            with self.assertRaisesRegex(EditError, "edits change lint suppressions"):
                preview_fixes(path, rules=[Rule("TEAM001", rule)])
            self.assertEqual(path.read_text(), "x = 1\n")

    def test_cli_preserves_encoding_line_endings_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.py"
            raw = "# coding: latin-1\r\ncafé = 1  \r\nlast = 2\t".encode("latin-1")
            source.write_bytes(raw)
            command = [sys.executable, "-m", "peaches", "fix", str(source)]
            result = subprocess.run(
                command, capture_output=True, check=False, timeout=10
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("-café = 1  \n", result.stdout.decode())
            self.assertIn("+café = 1\n", result.stdout.decode())
            self.assertIn(b"\\ No newline at end of file", result.stdout)
            self.assertEqual(source.read_bytes(), raw)
            result = subprocess.run(
                [*command, "--apply"], capture_output=True, check=False, timeout=10
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                source.read_bytes(),
                "# coding: latin-1\r\ncafé = 1\r\nlast = 2".encode("latin-1"),
            )
            self.assertEqual(preview_fixes(source), ())
            source.write_bytes(codecs.BOM_UTF8 + b"pass  \r\n")
            (plan,) = preview_fixes(source)
            plan.apply()
            self.assertEqual(source.read_bytes(), codecs.BOM_UTF8 + b"pass\r\n")

    def test_stale_conflicting_and_unsafe_edits(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source.py"
            path.write_bytes(b"x = 1  \n")
            (plan,) = preview_fixes(path)
            path.write_bytes(b"x = 2  \n")
            with self.assertRaisesRegex(EditError, "changed since preview"):
                plan.apply()
            with self.assertRaisesRegex(EditError, "no longer matches"):
                plan_edits(
                    path,
                    [SourceEdit(span(4, 5), "3", "1", "unsafe")],
                    allow_unsafe=True,
                )
            with self.assertRaisesRegex(EditError, "overlapping"):
                plan_edits(
                    path,
                    [
                        SourceEdit(span(5, 7), "", "  ", "safe"),
                        SourceEdit(span(6, 7), "", " ", "safe"),
                    ],
                )
            with self.assertRaisesRegex(EditError, "unsafe edits require"):
                plan_edits(path, [SourceEdit(span(4, 5), "3", "2", "unsafe")])
            with self.assertRaisesRegex(EditError, "change the syntax tree"):
                plan_edits(path, [SourceEdit(span(4, 5), "3", "2", "safe")])
            with self.assertRaisesRegex(EditError, "PY001"):
                plan_edits(
                    path,
                    [SourceEdit(span(4, 5), "(", "2", "unsafe")],
                    allow_unsafe=True,
                )
            plan = plan_edits(
                path, [SourceEdit(span(4, 5), "3", "2", "unsafe")], allow_unsafe=True
            )
            plan.apply()
            self.assertEqual(path.read_bytes(), b"x = 3  \n")

    def test_recheck_rejects_a_rule_with_non_idempotent_edits(self):
        def rule(context):
            text = context.source[0]
            if text in "xy":
                replacement = "y" if text == "x" else "x"
                edit = SourceEdit(span(0, 1), replacement, text, "unsafe")
                yield Finding(edit.span, "rename", edits=(edit,))

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source.py"
            path.write_text("x = 1\n")
            selected = [Rule("TEAM001", rule)]
            self.assertEqual(preview_fixes(path, rules=selected), ())
            with self.assertRaisesRegex(EditError, "not idempotent"):
                preview_fixes(path, rules=selected, allow_unsafe=True)
            self.assertEqual(path.read_text(), "x = 1\n")
