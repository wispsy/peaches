"""Read-only syntax and metadata checks for pyproject.toml."""

import re
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path

from parse_py3 import Position, Span

from .project_metadata import metadata_issues
from .rules import Finding, Rule, RuleContext
from .toml_keys import TomlKeys

if sys.version_info >= (3, 14):
    from parse_toml import ParseError, parse

_LEGACY_LOCATION = re.compile(r" \(at line (\d+), column (\d+)\)$")
_EOF_LOCATION = " (at end of document)"


def toml_position(source: str, line: int, column: int) -> Position:
    """Translate TOML character coordinates into report UTF-8 coordinates."""
    lines = source.split("\n")
    prefix = "\n".join((*lines[:line - 1], lines[line - 1][:column - 1]))
    # TOML counts LF and CRLF as newlines. Report coordinates also recognize
    # a bare CR, which can appear in an invalid document.
    report_lines = re.split(r"\r\n|\r|\n", prefix)
    return Position(len(report_lines), len(report_lines[-1].encode("utf-8")), len(prefix.encode("utf-8")))


def _legacy_error(source: str, error: tomllib.TOMLDecodeError) -> tuple[str, int, int]:
    message = str(error)
    if match := _LEGACY_LOCATION.search(message):
        return message[:match.start()], int(match[1]), int(match[2])
    if message.endswith(_EOF_LOCATION):
        line = source.count("\n") + 1
        column = len(source.rsplit("\n", 1)[-1]) + 1
        return message.removesuffix(_EOF_LOCATION), line, column
    return message, 1, 1


def _project_document(source: str) -> tuple[dict, tuple[str, int, int] | None]:
    if sys.version_info >= (3, 14):
        try:
            return parse(source).value, None
        except ParseError as error:
            if error.code == "limit-exceeded":
                raise ValueError(str(error)) from error
            return {}, (error.message, error.line, error.column)
    else:
        try:
            return tomllib.loads(source), None
        except tomllib.TOMLDecodeError as error:
            return {}, _legacy_error(source, error)
        except RecursionError as error:
            raise ValueError("document exceeds the TOML parser nesting limit") from error


def _invalid_pyproject(context: RuleContext) -> Iterator[Finding]:
    document, error = _project_document(context.source)
    if error:
        message, line, column = error
        start = toml_position(context.source, line, column)
        yield Finding(Span(start, start), f"Invalid pyproject.toml: {message}")
        return
    issues = tuple(metadata_issues(document, Path(context.path).parent.resolve()))
    if issues:
        keys = TomlKeys(context.source)
        for issue in issues:
            yield Finding(keys.span(issue.path), f"Invalid pyproject.toml: {issue.message}")


RUF200 = Rule("RUF200", _invalid_pyproject, category="syntax", project_file=True)
