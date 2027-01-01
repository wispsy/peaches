"""Validate source edits and apply them without in-place writes."""

import difflib
import io
import os
import re
import stat
import tempfile
import tokenize
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .analysis import AnalysisSession, SourceContext, analyse_source
from .diagnostics import Diagnostic, SourceEdit
from .discovery import select_sources
from .rules import (
    IgnoreDirectives,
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
        try:
            mode = self.path.lstat().st_mode
            if stat.S_ISREG(mode) and self.path.read_bytes() == self._original:
                return mode
        except FileNotFoundError as error:
            raise EditError(f"{self.path}: source changed since preview") from error
        raise EditError(f"{self.path}: source changed since preview")


@dataclass(frozen=True)
class _ChangedRange:
    original_start: int
    original_end: int
    revised_start: int
    revised_end: int


def _apply_to_text(
    file: SourceContext, edits: tuple[SourceEdit, ...]
) -> tuple[str, tuple[_ChangedRange, ...]]:
    source = file.source.encode("utf-8")
    parts = []
    changes = []
    shift = 0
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
        replacement_bytes = replacement.encode("utf-8")
        parts.extend((source[cursor:lo], replacement_bytes))
        if original != replacement:
            revised_start = lo + shift
            revised_end = revised_start + len(replacement_bytes)
            changes.append(_ChangedRange(lo, hi, revised_start, revised_end))
            shift = revised_end - hi
        previous_start = lo
        cursor = hi
    return b"".join((*parts, source[cursor:])).decode("utf-8"), tuple(changes)


def _mapped_offset(
    changes: tuple[_ChangedRange, ...], offset: int, *, at_end: bool = False
) -> int | None:
    # An insertion at a span boundary belongs to neither the span ending
    # there nor the span starting there. Keep each boundary with its text.
    search = bisect_left if at_end else bisect_right
    index = search(changes, offset, key=lambda change: change.original_start)
    if not index:
        return offset
    change = changes[index - 1]
    if offset >= change.original_end:
        return offset + change.revised_end - change.original_end
    if offset == change.original_start:
        return change.revised_start
    return None


def _findings(
    diagnostics: tuple[Diagnostic, ...], changes: tuple[_ChangedRange, ...] = ()
) -> Counter:
    counts = Counter()
    for item in diagnostics:
        start, end = item.span.start.byte_offset, item.span.end.byte_offset
        mapped_start = _mapped_offset(changes, start)
        mapped_end = _mapped_offset(changes, end, at_end=start != end)
        if mapped_start is None or mapped_end is None:
            continue
        if start < end and mapped_start >= mapped_end:
            continue
        counts[item.code, item.message, item.severity, mapped_start, mapped_end] += 1
    return counts


def _suppression_anchors(
    directives: IgnoreDirectives, changes: tuple[_ChangedRange, ...] = ()
) -> tuple[tuple[int, int, frozenset[str], bool], ...] | None:
    anchors = []
    for directive in directives.comments:
        comment = directive.start
        line_start = comment.byte_offset - comment.byte_column
        index = bisect_right(
            changes, line_start, key=lambda change: change.original_start
        )
        previous = changes[index - 1] if index else None
        # Preserve the original line prefix through the comment's opening
        # character. A whole-line shift is fine if the prefix stays intact.
        if previous is not None and previous.original_end > line_start:
            return None
        if (
            index < len(changes)
            and changes[index].original_start <= comment.byte_offset
        ):
            return None
        shift = previous.revised_end - previous.original_end if previous else 0
        anchors.append((line_start + shift, comment.byte_column, directive.codes, directive.file_wide))
    return tuple(anchors)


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


def _candidate_source(
    file: SourceContext, updated: str, encoding: str, feature_version: int | None
) -> tuple[bytes, SourceContext]:
    try:
        candidate = updated.encode(encoding)
    except UnicodeError as error:
        raise EditError(
            f"{file.path}: replacement cannot use the original encoding"
        ) from error
    revised = analyse_source(Path(file.path), candidate, feature_version)
    _valid_source(revised)
    revised_encoding, _ = tokenize.detect_encoding(io.BytesIO(candidate).readline)
    if revised.source != updated or revised_encoding != encoding:
        raise EditError(f"{file.path}: replacement changes the source encoding")
    return candidate, revised


def _require_unchanged_ast(file: SourceContext, revised: SourceContext) -> None:
    if not file.has_same_syntax(revised):
        raise EditError(f"{file.path}: a safe edit would change the syntax tree")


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
    inline: IgnoreDirectives | None = None,
    source_roots: tuple[Path, ...] = (),
) -> EditPlan:
    if any(edit.safety not in ("safe", "unsafe") for edit in edits):
        raise EditError(f"{file.path}: unknown edit safety")
    if not allow_unsafe and any(edit.safety == "unsafe" for edit in edits):
        raise EditError(f"{file.path}: unsafe edits require explicit opt-in")
    if not edits:
        return EditPlan(path, "", raw, raw)
    if not stat.S_ISREG(path.lstat().st_mode):
        raise EditError(f"{file.path}: expected a regular file for editing")
    encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
    if file.source.encode(encoding) != raw:
        raise EditError(f"{file.path}: source encoding does not round-trip")

    safe_edits = tuple(edit for edit in edits if edit.safety == "safe")
    if 0 < len(safe_edits) < len(edits):
        safe_text, _ = _apply_to_text(file, safe_edits)
        _, safe_source = _candidate_source(file, safe_text, encoding, feature_version)
        _require_unchanged_ast(file, safe_source)

    updated, changes = _apply_to_text(file, edits)
    candidate, revised = _candidate_source(file, updated, encoding, feature_version)
    if len(safe_edits) == len(edits):
        _require_unchanged_ast(file, revised)
    after = tuple(evaluate_file(revised, rules, source_roots=source_roots))
    if _findings(after) - _findings(before, changes):
        raise EditError(f"{file.path}: proposed edits introduce new findings")
    if inline is not None:
        revised_inline = inline_ignores(revised)
        if _suppression_anchors(inline, changes) != _suppression_anchors(
            revised_inline
        ):
            raise EditError(f"{file.path}: proposed edits change lint suppressions")
        before = tuple(visible_findings(before, inline))
        after = tuple(visible_findings(after, revised_inline))
        if _findings(after) - _findings(before, changes):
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
    return _plan_explicit(source, raw, file, edits, rules=rules, allow_unsafe=allow_unsafe)


def _plan_explicit(
    source: Path,
    raw: bytes,
    file: SourceContext,
    edits: Iterable[SourceEdit],
    *,
    rules: Iterable[Rule] = (),
    allow_unsafe: bool,
) -> EditPlan:
    _valid_source(file)
    ordered = selected_rules(rules)
    inline = inline_ignores(file)
    before = tuple(evaluate_file(file, ordered))
    return _plan(
        source.absolute(),
        raw,
        file,
        tuple(edits),
        ordered,
        before,
        file.feature_version,
        allow_unsafe=allow_unsafe,
        require_idempotence=False,
        inline=inline,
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
        nearest=True,
    )
    policy = LintPolicy.from_selection(selection, rules)

    def target(path: Path) -> int | None:
        return policy.target_for(path, selection.feature_version, feature_version)

    plans = []
    for path, raw, file in AnalysisSession(selection, target).files_for_editing():
        _valid_source(file)
        ordered = policy.rules_for(file.path)
        inline = inline_ignores(file)
        before = tuple(evaluate_file(file, ordered, source_roots=policy.source_roots))
        edits = _edits(tuple(visible_findings(before, inline)), allow_unsafe)
        if edits:
            plan = _plan(
                path.absolute(),
                raw,
                file,
                edits,
                ordered,
                before,
                target(path),
                allow_unsafe=allow_unsafe,
                require_idempotence=True,
                inline=inline,
                source_roots=policy.source_roots,
            )
            if plan.diff:
                plans.append(plan)
    return tuple(plans)
