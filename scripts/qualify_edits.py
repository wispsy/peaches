"""Check the edit contract with Python's compiler, tokenizer and exact bytes."""

import ast
import codecs
import io
import json
import tempfile
import tokenize
from pathlib import Path

from parse_py3 import Position, Span

from peaches import EditError, SourceEdit, plan_edits, preview_fixes


def edit(start, end, replacement, expected, safety="safe"):
    return SourceEdit(Span(Position(1, start, start), Position(1, end, end)), replacement, expected, safety)


def require_refusal(action, reason):
    try:
        action()
    except EditError as error:
        if reason in str(error):
            return
        raise
    raise AssertionError(f"Expected refusal for {reason}")


def main():
    evidence = {}
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "sample.py"
        fixtures = {
            "utf8_bom_crlf": (
                codecs.BOM_UTF8 + "café = 1  \r\n".encode(),
                codecs.BOM_UTF8 + "café = 1\r\n".encode(),
            ),
            "latin1_mixed_endings": (
                "# coding: latin-1\r\ncafé = 1  \nlast = 2\t".encode("latin-1"),
                "# coding: latin-1\r\ncafé = 1\nlast = 2".encode("latin-1"),
            ),
            "lf_final_newline": (b"x = 1  \ny = 2\n", b"x = 1\ny = 2\n"),
            "unterminated_line": (b"x = 1  ", b"x = 1"),
        }
        for name, (original, expected) in fixtures.items():
            path.write_bytes(original)
            plan, = preview_fixes(path, rules=None)
            assert path.read_bytes() == original and "@@" in plan.diff
            if not original.endswith((b"\n", b"\r")):
                assert plan.diff.count("\\ No newline at end of file") == 2
            plan.apply()
            result = path.read_bytes()
            assert result == expected
            encoding, _ = tokenize.detect_encoding(io.BytesIO(original).readline)
            assert tokenize.detect_encoding(io.BytesIO(result).readline)[0] == encoding
            assert ast.dump(ast.parse(original)) == ast.dump(ast.parse(result))
            assert preview_fixes(path) == ()
            evidence[name] = {"encoding": encoding, "ast_equal": True, "idempotent": True}

        path.write_bytes(b"x = 1  \n")
        plan, = preview_fixes(path)
        path.write_bytes(b"x = 2  \n")
        require_refusal(plan.apply, "changed since preview")
        require_refusal(
            lambda: plan_edits(path, [edit(5, 7, "", "  "), edit(6, 7, "", " ")]),
            "overlapping",
        )
        unsafe = edit(4, 5, "3", "2", "unsafe")
        require_refusal(lambda: plan_edits(path, [unsafe]), "unsafe edits require")
        assert path.read_bytes() == b"x = 2  \n"
        plan_edits(path, [unsafe], allow_unsafe=True).apply()
        assert ast.parse(path.read_bytes()).body[0].value.value == 3

        original = b"pass  # noqa: F401\n"
        path.write_bytes(original)
        require_refusal(
            lambda: plan_edits(path, [edit(6, 6, "\n", "")]),
            "change lint suppressions",
        )
        assert path.read_bytes() == original
        evidence["refusals"] = ["stale", "overlap", "unsafe_without_opt_in", "suppression_anchor"]
        evidence["unsafe_with_opt_in"] = True
    print(json.dumps({"schema": 1, "controls": evidence}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
