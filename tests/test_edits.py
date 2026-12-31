import codecs
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from parse_py3 import Position, Span

from peaches import EditError, Finding, Rule, SourceEdit, plan_edits, preview_fixes
from peaches.builtins import TRAILING_WHITESPACE


def span(start, end):
    return Span(Position(1, start, start), Position(1, end, end))


class EditTests(unittest.TestCase):
    def test_explicit_edits_validate_existing_suppression_anchors(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source.py"
            source = "pass  # noqa: F401\n"
            path.write_text(source, encoding="utf-8")
            detach = SourceEdit(span(6, 6), "\n", "", "safe")
            with self.assertRaisesRegex(EditError, "edits change lint suppressions"):
                plan_edits(path, [detach])
            self.assertEqual(path.read_text(encoding="utf-8"), source)

            prepend = SourceEdit(span(0, 0), "# heading\n", "", "safe")
            plan_edits(path, [prepend]).apply()
            self.assertEqual(path.read_text(encoding="utf-8"), "# heading\n" + source)

    def test_rule_fix_cannot_add_an_inline_suppression(self):
        def rule(context):
            point = context.position(1, 5)
            location = Span(point, point)
            edit = SourceEdit(location, "  # peaches: ignore[TEAM001]", "", "safe")
            yield Finding(span(0, 1), "Example", edits=(edit,))

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source.py"
            path.write_text("x = 1\n")
            with self.assertRaisesRegex(EditError, "edits change lint suppressions"):
                preview_fixes(path, rules=[Rule("TEAM001", rule)])
            self.assertEqual(path.read_text(), "x = 1\n")

    def test_rule_fix_cannot_move_an_inline_suppression_with_the_same_codes(self):
        original = "x = 1  # peaches: ignore[TEAM002]\ny = 2\n"

        def move_comment(context):
            if not context.lines[0].startswith("x = 1  #"):
                return
            comment = context.lines[0].rstrip("\n")[5:]
            first = Span(context.position(1, 5), context.position(1, 5 + len(comment)))
            second = context.position(2, 5)
            edits = (
                SourceEdit(first, "", comment, "safe"),
                SourceEdit(Span(second, second), comment, "", "safe"),
            )
            yield Finding(span(0, 1), "Example", edits=edits)

        def detach_comment(context):
            if not context.lines[0].startswith("x = 1  #"):
                return
            point = context.position(1, 7)
            edit = SourceEdit(Span(point, point), "\n", "", "safe")
            yield Finding(span(0, 1), "Example", edits=(edit,))

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source.py"
            path.write_bytes(original.encode())
            for rule in (move_comment, detach_comment):
                with self.subTest(rule=rule.__name__):
                    with self.assertRaisesRegex(
                        EditError, "edits change lint suppressions"
                    ):
                        preview_fixes(path, rules=[Rule("TEAM001", rule)])
            self.assertEqual(path.read_text(), original)

    def test_rule_fix_can_shift_an_intact_directive_and_trim_trailing_space(self):
        def add_line(context):
            if not context.source.startswith("café"):
                return
            point = context.position(1, 0)
            edit = SourceEdit(Span(point, point), "# heading\n", "", "safe")
            yield Finding(Span(point, point), "Add heading", edits=(edit,))

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source.py"
            path.write_bytes("café = 1  # peaches: ignore[TEAM002]  \r\n".encode())
            (plan,) = preview_fixes(
                path, rules=[TRAILING_WHITESPACE, Rule("TEAM001", add_line)]
            )
            plan.apply()
            self.assertEqual(
                path.read_bytes(),
                "# heading\r\ncafé = 1  # peaches: ignore[TEAM002]\r\n".encode(),
            )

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

    def test_deleted_preview_target_does_not_reappear(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source.py"
            path.write_bytes(b"pass  \n")
            plan, = preview_fixes(path)
            path.unlink()
            with self.assertRaisesRegex(EditError, "source changed since preview"):
                plan.apply()
            self.assertEqual(list(path.parent.iterdir()), [])

    def test_mixed_edits_validate_the_safe_subset_and_complete_candidate(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source.py"
            original = b"x = 1  \n"
            path.write_bytes(original)

            safe_syntax_change = SourceEdit(span(4, 5), "2", "1", "safe")
            safe_trivia_removal = SourceEdit(span(5, 7), "", "  ", "safe")
            unsafe_rename = SourceEdit(span(0, 1), "y", "x", "unsafe")
            unsafe_syntax_error = SourceEdit(span(0, 1), "(", "x", "unsafe")
            with self.assertRaisesRegex(EditError, "a safe edit would change"):
                plan_edits(path, [unsafe_rename, safe_syntax_change], allow_unsafe=True)
            with self.assertRaisesRegex(EditError, "PY001"):
                plan_edits(
                    path, [safe_trivia_removal, unsafe_syntax_error], allow_unsafe=True
                )
            self.assertEqual(path.read_bytes(), original)

            plan = plan_edits(
                path, [safe_trivia_removal, unsafe_rename], allow_unsafe=True
            )
            plan.apply()
            self.assertEqual(path.read_bytes(), b"y = 1\n")

    def test_recheck_rejects_an_identical_finding_at_a_different_site(self):
        def rule(context):
            for statement in context.tree.body:
                if statement.value.value == 1:
                    yield Finding(context.span(statement), "Setting enabled")

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source.py"
            original = b"x = 1\ny = 0\n"
            path.write_bytes(original)
            second_value = Span(Position(2, 4, 10), Position(2, 5, 11))
            with self.assertRaisesRegex(EditError, "introduce new findings"):
                plan_edits(
                    path,
                    [
                        SourceEdit(span(4, 5), "0", "1", "unsafe"),
                        SourceEdit(second_value, "1", "0", "unsafe"),
                    ],
                    rules=[Rule("TEAM001", rule, requires={"tree"})],
                    allow_unsafe=True,
                )
            self.assertEqual(path.read_bytes(), original)

    def test_recheck_tracks_findings_across_utf8_insertions_and_crlf(self):
        def rule(context):
            yield Finding(context.span(context.tree.body[0]), "Existing finding")

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "source.py"
            path.write_bytes(b"x = 1\r\n")
            plan = plan_edits(
                path,
                [
                    SourceEdit(span(0, 0), "# café\n", "", "safe"),
                    SourceEdit(span(5, 5), "  # note", "", "safe"),
                ],
                rules=[Rule("TEAM001", rule, requires={"tree"})],
            )
            plan.apply()
            self.assertEqual(path.read_bytes(), "# café\r\nx = 1  # note\r\n".encode())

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
