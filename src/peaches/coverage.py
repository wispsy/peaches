"""Collect and combine versioned Python line-coverage facts."""

import ast
import dis
import hashlib
import sys
import tokenize
from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from fnmatch import fnmatchcase
from io import BytesIO
from pathlib import Path
from types import CodeType


def _executable_lines(code: CodeType) -> frozenset[int]:
    lines = {
        line for _, line in dis.findlinestarts(code) if line is not None and line > 0
    }
    for item in code.co_consts:
        if isinstance(item, CodeType):
            # CPython 3.14 executes deferred annotation evaluation separately.
            if (
                sys.version_info >= (3, 14)
                and item.co_name == "__annotate__"
                and item.co_argcount == item.co_posonlyargcount == 1
                and item.co_varnames[0] == "format"
            ):
                continue
            lines.update(_executable_lines(item))
    return frozenset(lines)


def _statement_lines(
    source: bytes, path: Path
) -> tuple[tuple[int, ...], dict[int, int]]:
    starts = {}
    statement_start = None
    trivia = {
        tokenize.ENCODING,
        tokenize.COMMENT,
        tokenize.NL,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.ENDMARKER,
    }
    for token in tokenize.tokenize(BytesIO(source).readline):
        if token.type in trivia:
            continue
        if token.type == tokenize.NEWLINE:
            if statement_start is not None:
                for line in range(statement_start + 1, token.end[0] + 1):
                    starts[line] = statement_start
            statement_start = None
        elif statement_start is None:
            statement_start = token.start[0]

    tree = compile(
        source, str(path), "exec", flags=ast.PyCF_ONLY_AST, dont_inherit=True
    )
    code = compile(tree, str(path), "exec", dont_inherit=True)
    placeholders = {
        lineno
        for lineno, text in enumerate(source.splitlines(), 1)
        if text.split(b"#", 1)[0].strip() == b"..."
    }
    docstrings = set()
    for node in ast.walk(tree):
        if (
            isinstance(
                node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
            )
            and ast.get_docstring(node, clean=False) is not None
        ):
            docstrings.add(node.body[0].lineno)
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and len(node.body) == 1
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and node.body[0].value.value is Ellipsis
        ):
            placeholders.add(node.lineno)
            placeholders.update(
                starts.get(decorator.lineno, decorator.lineno)
                for decorator in node.decorator_list
            )
    logical = (
        {starts.get(line, line) for line in _executable_lines(code)}
        - docstrings
        - placeholders
    )
    return tuple(sorted(logical)), starts


@dataclass(frozen=True)
class FileCoverage:
    path: str
    sha256: str
    executable: tuple[int, ...]
    executed: tuple[int, ...]

    @property
    def missing(self) -> tuple[int, ...]:
        return tuple(sorted(set(self.executable) - set(self.executed)))


@dataclass(frozen=True)
class LineCoverage:
    files: tuple[FileCoverage, ...]

    @property
    def statements(self) -> int:
        return sum(len(file.executable) for file in self.files)

    @property
    def covered(self) -> int:
        return sum(len(file.executed) for file in self.files)

    @property
    def percent(self) -> float:
        if not self.statements:
            raise ValueError("Coverage requires at least one executable line")
        return 100 * self.covered / self.statements

    def to_dict(self) -> dict:
        return {
            "schema": 1,
            "kind": "line",
            "statements": self.statements,
            "covered": self.covered,
            "percent": self.percent,
            "files": [asdict(file) | {"missing": file.missing} for file in self.files],
        }

    @classmethod
    def from_dict(cls, payload: dict) -> "LineCoverage":
        if payload["schema"] != 1 or payload["kind"] != "line":
            raise ValueError("Unsupported coverage report")
        files = tuple(
            FileCoverage(
                file["path"],
                file["sha256"],
                tuple(file["executable"]),
                tuple(file["executed"]),
            )
            for file in payload["files"]
        )
        if any(
            not isinstance(file.path, str)
            or not file.path
            or not isinstance(file.sha256, str)
            or len(file.sha256) != 64
            or any(
                type(line) is not int or line < 1
                for line in (*file.executable, *file.executed)
            )
            or file.executable != tuple(sorted(set(file.executable)))
            or file.executed != tuple(sorted(set(file.executed)))
            or not set(file.executed) <= set(file.executable)
            for file in files
        ) or [file.path for file in files] != sorted({file.path for file in files}):
            raise ValueError("Invalid line-coverage facts")
        coverage = cls(files)
        if (
            not coverage.statements
            or coverage.to_dict()["percent"] != payload["percent"]
        ):
            raise ValueError("Invalid coverage totals")
        return coverage

    def merge(self, other: "LineCoverage") -> "LineCoverage":
        if [(f.path, f.sha256, f.executable) for f in self.files] != [
            (f.path, f.sha256, f.executable) for f in other.files
        ]:
            raise ValueError("Coverage inventories or source revisions differ")
        return LineCoverage(
            tuple(
                replace(
                    file,
                    executed=tuple(sorted(set(file.executed) | set(incoming.executed))),
                )
                for file, incoming in zip(self.files, other.files, strict=True)
            )
        )


class LineCollector:
    """Measure Python line events for a source tree in the current thread."""

    def __init__(self, source: Path | str, *, exclude: Iterable[str] = ()):
        self.root = Path(source).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("Coverage source must be a directory")
        patterns = tuple(exclude)
        self.files = {}
        self.executed = {}
        self.statement_starts = {}
        self._codes = {}
        for path in sorted(self.root.rglob("*.py")):
            relative = path.relative_to(self.root)
            if (
                any(
                    part.startswith(".") or part == "__pycache__"
                    for part in relative.parts
                )
                or any(
                    fnmatchcase(relative.as_posix(), pattern) for pattern in patterns
                )
                or not path.is_file()
                or path.resolve() != path
            ):
                continue
            text = path.read_bytes()
            lines, starts = _statement_lines(text, path)
            self.files[str(path)] = FileCoverage(
                relative.as_posix(),
                hashlib.sha256(text).hexdigest(),
                lines,
                (),
            )
            self.executed[str(path)] = set()
            self.statement_starts[str(path)] = starts
        if not any(file.executable for file in self.files.values()):
            raise ValueError("Coverage source contains no executable lines")

    def _trace(self, frame, event, argument):
        code = frame.f_code
        if code not in self._codes:
            filename = code.co_filename
            self._codes[code] = self.executed.get(filename)
            if self._codes[code] is None and filename and not filename.startswith("<"):
                self._codes[code] = self.executed.get(str(Path(filename).resolve()))
        lines = self._codes[code]
        if lines is None:
            return None
        if event == "line":
            lines.add(frame.f_lineno)
        return self._trace

    def __enter__(self):
        if sys.gettrace() is not None:
            raise RuntimeError("Line coverage requires an available interpreter trace")
        sys.settrace(self._trace)
        return self

    def __exit__(self, *_):
        sys.settrace(None)

    def report(self) -> LineCoverage:
        files = []
        for path, file in self.files.items():
            if hashlib.sha256(Path(path).read_bytes()).hexdigest() != file.sha256:
                raise ValueError(
                    f"Coverage source changed during measurement: {file.path}"
                )
            starts = self.statement_starts[path]
            executed = {starts.get(line, line) for line in self.executed[path]}
            executed = tuple(sorted(set(file.executable) & executed))
            files.append(replace(file, executed=executed))
        return LineCoverage(tuple(files))
