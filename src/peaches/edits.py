"""Validate source edits and apply them without in-place writes."""

import ast
import difflib
import io
import os
import re
import stat
import tempfile
import tokenize
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .analysis import SourceContext, analyse_source
from .diagnostics import Diagnostic, SourceEdit
from .discovery import select_sources, source_paths
from .rules import (
    LintPolicy,
    Rule,
    evaluate_file,
    inline_ignores,
    selected_rules,
    visible_findings,
)

_NEWLINE = re.compile(r"\r\n|\n|\r")
_TRIVIA = {"COMMENT", "INDENT", "DEDENT", "NEWLINE", "NL", "ENDMARKER"}


class EditError(ValueError):
    """An edit cannot be validated or applied to the current source."""


@dataclass(frozen=True)
class EditPlan:
    path: Path
    diff: str
    _original: bytes = field(repr=False)
    _candidate: bytes = field(repr=False)

    def apply(self) -> None:
        """Replace the file atomically after checking the original bytes."""
        if self._candidate == self._original:
            return
        mode = self._check_current()
        descriptor, name = tempfile.mkstemp(dir=self.path.parent, prefix=".peaches-")
        temporary = Path(name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(self._candidate)
            temporary.chmod(stat.S_IMODE(mode))
            self._check_current()
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def _check_current(self) -> int:
        mode = self.path.lstat().st_mode
        if not stat.S_ISREG(mode) or self.path.read_bytes() != self._original:
            raise EditError(f"{self.path}: source changed since preview")
        return mode


def _apply_to_text(file: SourceContext, edits: tuple[SourceEdit, ...]) -> str:
    source = file.source.encode("utf-8")
    parts = []
    previous_start = -1
    cursor = 0
    for edit in sorted(edits, key=lambda item: item.span.start.byte_offset):
        start, end = edit.span.start, edit.span.end
        for point in (start, end):
            if file.position(point.line, point.byte_column) != point:
                raise EditError(f"{file.path}: invalid edit coordinates")
        lo, hi = start.byte_offset, end.byte_offset
        if lo < cursor or lo == previous_start or hi < lo:
            raise EditError(f"{file.path}: overlapping or reversed edits")
        try:
            original = source[lo:hi].decode("utf-8")
            source[cursor:lo].decode("utf-8")
        except UnicodeDecodeError as error:
            raise EditError(f"{file.path}: edit splits a UTF-8 character") from error
        if original != edit.expected:
            raise EditError(f"{file.path}: expected edit text no longer matches")
        if edit.safety == "safe" and any(
            token.kind not in _TRIVIA
            and (
                token.span.start < start < token.span.end
                or token.span.start < end < token.span.end
            )
            for token in file.tokens
        ):
            raise EditError(f"{file.path}: a safe edit splits a token")

        local = _NEWLINE.search(file.lines[start.line - 1]) or _NEWLINE.search(
            file.source
        )
        fallback = local.group() if local else "\n"
        endings = iter(_NEWLINE.findall(original))
        replacement = _NEWLINE.sub(
            lambda _, endings=endings, fallback=fallback: next(endings, fallback),
            edit.replacement,
        )
        parts.extend((source[cursor:lo], replacement.encode("utf-8")))
        previous_start = lo
        cursor = hi
    return b"".join((*parts, source[cursor:])).decode("utf-8")


def _findings(diagnostics: tuple[Diagnostic, ...]) -> Counter:
    return Counter((item.code, item.message, item.severity) for item in diagnostics)


def _edit_diff(path: Path, original: str, candidate: str) -> str:
    def lines(text: str) -> list[str]:
        return list(io.StringIO(_NEWLINE.sub("\n", text)))

    return "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
        for line in difflib.unified_diff(
            lines(original),
            lines(candidate),
            fromfile=path.as_posix(),
            tofile=path.as_posix(),
        )
    )


def _valid_source(file: SourceContext) -> None:
    if file.diagnostics:
        diagnostic = file.diagnostics[0]
        raise EditError(f"{file.path}: {diagnostic.code} {diagnostic.message}")


def _edits(
    diagnostics: tuple[Diagnostic, ...], allow_unsafe: bool
) -> tuple[SourceEdit, ...]:
    return tuple(
        dict.fromkeys(
            edit
            for diagnostic in diagnostics
            for edit in diagnostic.edits
            if allow_unsafe or edit.safety != "unsafe"
        )
    )


def _plan(
    path: Path,
    raw: bytes,
    file: SourceContext,
    edits: tuple[SourceEdit, ...],
    rules: tuple[Rule, ...],
    before: tuple[Diagnostic, ...],
    feature_version: int | None,
    *,
    allow_unsafe: bool,
    require_idempotence: bool,
    inline: dict[int, frozenset[str]] | None = None,
) -> EditPlan:
    if any(edit.safety not in ("safe", "unsafe") for edit in edits):
        raise EditError(f"{file.path}: unknown edit safety")
    if not allow_unsafe and any(edit.safety == "unsafe" for edit in edits):
        raise EditError(f"{file.path}: unsafe edits require explicit opt-in")
    if not edits:
        return EditPlan(path, "", raw, raw)
    if not stat.S_ISREG(path.lstat().st_mode):
        raise EditError(f"{file.path}: expected a regular file for editing")
    updated = _apply_to_text(file, edits)
    encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
    try:
        if file.source.encode(encoding) != raw:
            raise EditError(f"{file.path}: source encoding does not round-trip")
        candidate = updated.encode(encoding)
    except UnicodeError as error:
        raise EditError(
            f"{file.path}: replacement cannot use the original encoding"
        ) from error
    revised = analyse_source(Path(file.path), candidate, feature_version)
    _valid_source(revised)
    if revised.source != updated:
        raise EditError(f"{file.path}: replacement changes the source encoding")
    revised_encoding, _ = tokenize.detect_encoding(io.BytesIO(candidate).readline)
    if revised_encoding != encoding:
        raise EditError(f"{file.path}: replacement changes the source encoding")
    if all(edit.safety == "safe" for edit in edits) and ast.dump(file.tree) != ast.dump(
        revised.tree
    ):
        raise EditError(f"{file.path}: a safe edit would change the syntax tree")
    after = tuple(evaluate_file(revised, rules))
    if _findings(after) - _findings(before):
        raise EditError(f"{file.path}: proposed edits introduce new findings")
    if inline is not None:
        revised_inline = inline_ignores(revised)
        if tuple(inline.values()) != tuple(revised_inline.values()):
            raise EditError(f"{file.path}: proposed edits change lint suppressions")
        before = tuple(visible_findings(before, inline))
        after = tuple(visible_findings(after, revised_inline))
        if _findings(after) - _findings(before):
            raise EditError(f"{file.path}: proposed edits expose suppressed findings")
    if require_idempotence and _edits(after, allow_unsafe):
        raise EditError(f"{file.path}: proposed rule edits are not idempotent")
    return EditPlan(
        path, _edit_diff(Path(file.path), file.source, revised.source), raw, candidate
    )


def plan_edits(
    path: str | Path,
    edits: Iterable[SourceEdit],
    *,
    rules: Iterable[Rule] = (),
    allow_unsafe: bool = False,
    feature_version: int | None = None,
) -> EditPlan:
    """Validate explicit edits against one file and return a preview."""
    source = Path(path)
    raw = source.read_bytes()
    file = analyse_source(source, raw, feature_version)
    _valid_source(file)
    ordered = selected_rules(rules)
    before = tuple(evaluate_file(file, ordered))
    return _plan(
        source.absolute(),
        raw,
        file,
        tuple(edits),
        ordered,
        before,
        feature_version,
        allow_unsafe=allow_unsafe,
        require_idempotence=False,
    )


def preview_fixes(
    paths: Iterable[str | Path] | str | Path | None = None,
    *,
    rules: Iterable[Rule] | None = None,
    allow_unsafe: bool = False,
    source_roots: Iterable[str | Path] | None = None,
    exclude: Iterable[str] | None = None,
    feature_version: int | None = None,
    config: str | Path | None = None,
) -> tuple[EditPlan, ...]:
    """Preview validated, idempotent edits from the selected rules."""
    selection = select_sources(
        paths,
        source_roots=source_roots,
        exclude=exclude,
        feature_version=feature_version,
        config=config,
    )
    policy = LintPolicy.from_selection(selection, rules)
    plans = []
    for path in sorted(source_paths(selection)):
        raw = path.read_bytes()
        file = analyse_source(path, raw, selection.feature_version)
        _valid_source(file)
        ordered = policy.rules_for(file.path)
        inline = inline_ignores(file)
        before = tuple(evaluate_file(file, ordered))
        edits = _edits(tuple(visible_findings(before, inline)), allow_unsafe)
        if edits:
            plan = _plan(
                path.absolute(),
                raw,
                file,
                edits,
                ordered,
                before,
                selection.feature_version,
                allow_unsafe=allow_unsafe,
                require_idempotence=True,
                inline=inline,
            )
            if plan.diff:
                plans.append(plan)
    return tuple(plans)
