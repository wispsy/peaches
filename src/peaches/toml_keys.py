"""Find key ranges in TOML that has already passed syntax validation."""

import re
import tomllib
from bisect import bisect_right
from collections.abc import Iterator

from parse_py3 import Position, Span

# Treat strings and comments as units, including multiline strings ending in
# four or five quotes. Only punctuation outside them can separate keys.
_TOKEN = re.compile(
    rb'(?P<string>"""(?:[^"\\]|\\[\s\S]|"(?!""))*"""{1,3}'
    rb"|'''(?:[^']|'(?!''))*'''{1,3}"
    rb"""|"(?:[^"\\]|\\.)*"|'[^']*')"""
    rb"|(?P<space>[ \t\r]+)|(?P<comment>#[^\r\n]*)"
    rb"|[.\[\]{},=\n]|[^ \t\r\n.#\[\]{},=\"']+"
)
type KeyPath = tuple[str, ...]


def toml_comments(source: str) -> Iterator[tuple[int, str]]:
    """Yield physical line numbers and TOML comments outside strings."""
    data = source.encode("utf-8")
    starts = [0, *(match.end() for match in re.finditer(b"\n", data))]
    for token in _TOKEN.finditer(data):
        if token.lastgroup == "comment":
            yield bisect_right(starts, token.start()), token[0].decode("utf-8")


def _key_text(token: bytes) -> str:
    key = token.decode("utf-8")
    if key.startswith('"'):
        return next(iter(tomllib.loads(f"{key}=0")))
    if key.startswith("'"):
        return key[1:-1]
    return key


class TomlKeys:
    """Index table and assignment keys by their decoded dotted path."""

    def __init__(self, source: str):
        data = source.encode("utf-8")
        self._line_starts = [0, *(match.end() for match in re.finditer(b"\n", data))]
        self._keys: dict[KeyPath, tuple[int, int]] = {}
        self._implied: dict[KeyPath, tuple[int, int]] = {}
        tokens = (
            token for token in _TOKEN.finditer(data)
            if token.lastgroup not in {"space", "comment"}
        )
        table = ()
        for token in tokens:
            value = token[0]
            if value == b"\n":
                continue
            if value == b"[":
                first = next(tokens)
                if first[0] == b"[":
                    first = next(tokens)
                table = self._read_key(tokens, first, (), b"]")
                # The rest of the header is an optional closing bracket.
                for tail in tokens:
                    if tail[0] == b"\n":
                        break
            else:
                key = self._read_key(tokens, token, table, b"=")
                self._read_value(tokens, key, frozenset({b"\n"}))

    def _read_key(
        self, tokens: Iterator[re.Match[bytes]], token: re.Match[bytes], prefix: KeyPath, end: bytes,
    ) -> KeyPath:
        path = prefix
        while True:
            path = (*path, _key_text(token[0]))
            if next(tokens)[0] == end:
                self._keys.setdefault(path, token.span())
                return path
            self._implied.setdefault(path, token.span())
            token = next(tokens)

    def _read_value(
        self, tokens: Iterator[re.Match[bytes]], path: KeyPath, ends: frozenset[bytes],
    ) -> bytes | None:
        depth = 0
        for token in tokens:
            value = token[0]
            if depth == 0:
                if value in ends:
                    return value
                if value == b"{":
                    self._read_inline_table(tokens, path)
            if value == b"[":
                depth += 1
            elif value == b"]":
                depth -= 1
        return None

    def _read_inline_table(self, tokens: Iterator[re.Match[bytes]], path: KeyPath) -> None:
        for token in tokens:
            if token[0] == b"}":
                return
            if token[0] != b"\n":
                key = self._read_key(tokens, token, path, b"=")
                if self._read_value(tokens, key, frozenset({b",", b"}"})) == b"}":
                    return

    def span(self, path: KeyPath) -> Span:
        while path:
            location = self._keys.get(path) or self._implied.get(path)
            if location is not None:
                return Span(*(self._position(offset) for offset in location))
            path = path[:-1]
        start = self._position(0)
        return Span(start, start)

    def _position(self, offset: int) -> Position:
        line = bisect_right(self._line_starts, offset)
        return Position(line, offset - self._line_starts[line - 1], offset)
