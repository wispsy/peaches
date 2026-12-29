"""Read-only syntax and metadata checks for pyproject.toml."""

import re
from collections.abc import Iterator
from pathlib import Path

from parse_py3 import Position, Span
from parse_toml import ParseError, parse

from .rules import Finding, Rule, RuleContext
from .toml_keys import TomlKeys

def toml_position(source: str, line: int, column: int) -> Position:
    """Translate TOML character coordinates into report UTF-8 coordinates."""
    lines = source.split("\n")
    prefix = "\n".join((*lines[:line - 1], lines[line - 1][:column - 1]))
    # TOML counts LF and CRLF as newlines. Report coordinates also recognize
    # a bare CR, which can appear in an invalid document.
    report_lines = re.split(r"\r\n|\r|\n", prefix)
    return Position(len(report_lines), len(report_lines[-1].encode("utf-8")), len(prefix.encode("utf-8")))


def _invalid_pyproject(context: RuleContext) -> Iterator[Finding]:
    from .project_metadata import metadata_issues

    try:
        document = parse(context.source).value
    except ParseError as error:
        if error.code == "limit-exceeded":
            raise ValueError(str(error)) from error
        start = toml_position(context.source, error.line, error.column)
        yield Finding(Span(start, start), f"Invalid pyproject.toml: {error.message}")
        return
    issues = tuple(metadata_issues(document, Path(context.path).parent.resolve()))
    if issues:
        keys = TomlKeys(context.source)
        for issue in issues:
            yield Finding(keys.span(issue.path), f"Invalid pyproject.toml: {issue.message}")


RUF200 = Rule("RUF200", _invalid_pyproject, category="syntax", project_file=True)
