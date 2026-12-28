"""Collect and combine versioned Python line-coverage facts."""

import ast
import dis
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import threading
import tokenize
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, replace
from fnmatch import fnmatchcase
from io import BytesIO
from pathlib import Path
from types import CodeType
from typing import Literal

_NO_COVER = re.compile(r"^#\s*pragma\s*:\s*no\s+cover\b", re.IGNORECASE)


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


def _is_catch_all(pattern: ast.pattern) -> bool:
    while isinstance(pattern, (ast.MatchAs, ast.MatchOr)):
        if isinstance(pattern, ast.MatchOr):
            pattern = pattern.patterns[-1]
        elif pattern.pattern is None:
            return True
        else:
            pattern = pattern.pattern
    return False


def _statement_lines(
    source: bytes, path: Path, exclude_lines: tuple[re.Pattern[str], ...]
) -> tuple[tuple[int, ...], dict[int, int], tuple[int, ...]]:
    starts = {}
    marked = set()
    statements = []
    statement_start = None
    depth = 0
    trivia = {
        tokenize.ENCODING,
        tokenize.COMMENT,
        tokenize.NL,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.ENDMARKER,
    }
    for token in tokenize.tokenize(BytesIO(source).readline):
        if token.type == tokenize.INDENT:
            depth += 1
        if token.type == tokenize.DEDENT:
            depth -= 1
        if token.type == tokenize.COMMENT and _NO_COVER.match(token.string):
            marked.add(token.start[0])
        if token.type in trivia:
            continue
        if token.type == tokenize.NEWLINE:
            if statement_start is not None:
                for line in range(statement_start + 1, token.end[0] + 1):
                    starts[line] = statement_start
            statement_start = None
        elif statement_start is None:
            statement_start = token.start[0]
            statements.append((statement_start, depth))

    if exclude_lines:
        encoding = tokenize.detect_encoding(BytesIO(source).readline)[0]
        marked.update(
            line for line, text in enumerate(source.decode(encoding).splitlines(), 1)
            if any(pattern.search(text) for pattern in exclude_lines)
        )
    excluded = {starts.get(line, line) for line in marked}

    tree = compile(
        source, str(path), "exec", flags=ast.PyCF_ONLY_AST, dont_inherit=True
    )
    code = compile(tree, str(path), "exec", dont_inherit=True)
    source_lines = source.splitlines()
    bare_ellipses = {
        lineno
        for lineno, text in enumerate(source_lines, 1)
        if text.split(b"#", 1)[0].strip() == b"..."
    }
    docstrings = set()
    catch_all_cases = []
    definitions = []
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and source_lines[node.lineno - 1].lstrip().startswith(
            (b"if TYPE_CHECKING:", b"if typing.TYPE_CHECKING:")
        ):
            excluded.add(node.lineno)
        if isinstance(node, ast.match_case) and node.guard is None and _is_catch_all(node.pattern):
            catch_all_cases.append(node)
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            definitions.append(node)
        if (
            isinstance(
                node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
            )
            and ast.get_docstring(node, clean=False) is not None
        ):
            docstrings.add(node.body[0].lineno)
        if (
            isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
            and node.value.value is Ellipsis and node.value.lineno in bare_ellipses
        ):
            excluded.add(starts.get(node.value.lineno, node.value.lineno))
    suite_depth = None
    for line, depth in statements:
        if suite_depth is not None and depth <= suite_depth:
            suite_depth = None
        if suite_depth is not None:
            excluded.add(line)
        elif line in excluded:
            suite_depth = depth
    for definition in definitions:
        first_line = (
            definition.decorator_list[0].lineno if definition.decorator_list else definition.lineno
        )
        is_stub = False
        if (
            isinstance(definition, (ast.FunctionDef, ast.AsyncFunctionDef))
            and len(definition.body) == 1
            and isinstance(body := definition.body[0], ast.Expr)
            and isinstance(body.value, ast.Constant)
            and body.value.value is Ellipsis
        ):
            line = source_lines[body.lineno - 1]
            inline = (
                line[:body.col_offset].rstrip().endswith(b":")
                and line[body.col_offset:].split(b"#", 1)[0].strip() == b"..."
            )
            standalone = body.lineno in bare_ellipses and body.lineno not in starts
            is_stub = inline or standalone
        if is_stub or not excluded.isdisjoint(range(first_line, definition.lineno + 1)):
            excluded.update(range(first_line, definition.end_lineno + 1))

    logical = sorted(
        {starts.get(line, line) for line in _executable_lines(code)} - docstrings
    )
    # Reports retain physical exclusion lines while totals use statement starts.
    excluded_logical = {starts.get(line, line) for line in excluded}
    for case in catch_all_cases:
        first = bisect_left(logical, case.body[0].lineno)
        last = bisect_right(logical, case.body[-1].end_lineno)
        if first < last and all(line in excluded_logical for line in logical[first:last]):
            pattern = case.pattern
            excluded.update(range(pattern.lineno, pattern.end_lineno + 1))
            excluded_logical.add(starts.get(pattern.lineno, pattern.lineno))
    executable = tuple(line for line in logical if line not in excluded_logical)
    return executable, starts, tuple(sorted(excluded))


@dataclass(frozen=True)
class FileCoverage:
    path: str
    sha256: str
    executable: tuple[int, ...]
    executed: tuple[int, ...]
    excluded: tuple[int, ...] = ()

    @property
    def missing(self) -> tuple[int, ...]:
        return tuple(sorted(set(self.executable) - set(self.executed)))


@dataclass(frozen=True)
class LineCoverage:
    files: tuple[FileCoverage, ...]
    scope: Literal["main-thread", "joined-threads"] = "main-thread"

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
            "scope": self.scope,
            "process_scope": "worker-only",
            "complete": True,
            "statements": self.statements,
            "covered": self.covered,
            "percent": self.percent,
            "files": [asdict(file) | {"missing": file.missing} for file in self.files],
        }

    @classmethod
    def from_dict(cls, payload: dict) -> "LineCoverage":
        if payload["schema"] != 1 or payload["kind"] != "line":
            raise ValueError("Unsupported coverage report")
        if payload.get("process_scope", "worker-only") != "worker-only" or payload.get(
            "complete", True
        ) is not True:
            raise ValueError("Expected complete worker-only line coverage")
        scope = payload.get("scope", "main-thread")
        if scope not in ("main-thread", "joined-threads"):
            raise ValueError("Invalid line-coverage scope")
        files = tuple(
            FileCoverage(
                file["path"],
                file["sha256"],
                tuple(file["executable"]),
                tuple(file["executed"]),
                tuple(file.get("excluded", ())),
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
                for line in (*file.executable, *file.executed, *file.excluded)
            )
            or file.executable != tuple(sorted(set(file.executable)))
            or file.executed != tuple(sorted(set(file.executed)))
            or file.excluded != tuple(sorted(set(file.excluded)))
            or not set(file.executed) <= set(file.executable)
            or not set(file.excluded).isdisjoint(file.executable)
            for file in files
        ) or [file.path for file in files] != sorted({file.path for file in files}):
            raise ValueError("Invalid line-coverage facts")
        coverage = cls(files, scope)
        if (
            not coverage.statements
            or coverage.percent != payload["percent"]
            or coverage.statements != payload["statements"]
            or coverage.covered != payload["covered"]
        ):
            raise ValueError("Invalid coverage totals")
        return coverage

    def merge(self, other: "LineCoverage") -> "LineCoverage":
        if self.scope != other.scope:
            raise ValueError("Coverage scopes differ")
        if [(f.path, f.sha256, f.executable, f.excluded) for f in self.files] != [
            (f.path, f.sha256, f.executable, f.excluded) for f in other.files
        ]:
            raise ValueError("Coverage inventories or source revisions differ")
        return LineCoverage(
            tuple(
                replace(
                    file,
                    executed=tuple(sorted(set(file.executed) | set(incoming.executed))),
                )
                for file, incoming in zip(self.files, other.files, strict=True)
            ),
            self.scope,
        )


class LineCollector:
    """Measure Python line events in the current thread and optional joined threads."""

    def __init__(
        self,
        source: Path | str,
        *,
        exclude: Iterable[str] = (),
        exclude_lines: Iterable[str] = (),
        include_threads: bool = False,
    ):
        self.root = Path(source).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("Coverage source must be a directory")
        self._exclude = tuple(exclude)
        try:
            line_patterns = tuple(re.compile(pattern) for pattern in exclude_lines)
        except re.error as error:
            raise ValueError(f"Invalid coverage line exclusion regex: {error}") from error
        self.files = {}
        self.executed = {}
        self.statement_starts = {}
        self._codes = {}
        self._include_threads = include_threads
        self._active = False
        self._unfinished_threads: tuple[str, ...] = ()
        self._owner = None
        self._trace_changed = False
        for path in sorted(self._source_paths()):
            text = path.read_bytes()
            lines, starts, excluded = _statement_lines(text, path, line_patterns)
            self.files[str(path)] = FileCoverage(
                path.relative_to(self.root).as_posix(),
                hashlib.sha256(text).hexdigest(),
                lines,
                (),
                excluded,
            )
            self.executed[str(path)] = set()
            self.statement_starts[str(path)] = starts
        if not any(file.executable for file in self.files.values()):
            raise ValueError("Coverage source contains no executable lines")

    def _source_paths(self) -> Iterable[Path]:
        for path in self.root.rglob("*.py"):
            relative = path.relative_to(self.root)
            if any(part.startswith(".") or part == "__pycache__" for part in relative.parts):
                continue
            if any(fnmatchcase(relative.as_posix(), pattern) for pattern in self._exclude):
                continue
            if path.is_file() and path.resolve() == path:
                yield path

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
        self._owner = threading.current_thread()
        if self._include_threads:
            if threading.gettrace() is not None:
                raise RuntimeError("Thread coverage requires an available threading trace")
            if self._other_threads():
                raise RuntimeError("Start thread coverage before launching worker threads")
            self._active = True
            threading.settrace(self._trace_thread)
        sys.settrace(self._trace)
        return self

    def __exit__(self, *_):
        self._trace_changed = sys.gettrace() != self._trace
        sys.settrace(None)
        if self._include_threads:
            self._trace_changed |= threading.gettrace() != self._trace_thread
            self._unfinished_threads = self._other_threads()
            self._active = False
            threading.settrace(None)

    def _other_threads(self) -> tuple[str, ...]:
        return tuple(sorted(thread.name for thread in threading.enumerate() if thread is not self._owner))

    def _trace_thread(self, frame, event, argument):
        if not self._active:
            sys.settrace(None)
            return None
        if self._trace(frame, event, argument) is not None:
            return self._trace_thread
        return None

    def report(self) -> LineCoverage:
        if self._active:
            raise RuntimeError("Finish thread collection before creating a report")
        if self._unfinished_threads:
            names = ", ".join(self._unfinished_threads)
            raise ValueError(f"Thread coverage is incomplete because threads were still running: {names}")
        if self._trace_changed:
            raise ValueError("Line coverage is incomplete because the worker trace changed")
        if {str(path) for path in self._source_paths()} != self.files.keys():
            raise ValueError("Coverage source inventory changed during measurement")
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
        return LineCoverage(
            tuple(files), "joined-threads" if self._include_threads else "main-thread"
        )


def collect_script_coverage(
    script: Path | str,
    source: Path | str,
    arguments: Sequence[str] = (),
    *,
    exclude: Iterable[str] = (),
    exclude_lines: Iterable[str] = (),
    include_threads: bool = False,
    timeout: float = 60,
) -> LineCoverage:
    """Measure one explicitly selected Python script in an isolated child."""
    script = Path(script).resolve(strict=True)
    if script.suffix != ".py" or not script.is_file():
        raise ValueError("Script coverage requires a Python source file")
    script_sha256 = hashlib.sha256(script.read_bytes()).hexdigest()
    settings = {
        "source": str(source),
        "exclude": list(exclude),
        "exclude_lines": list(exclude_lines),
        "include_threads": include_threads,
    }
    inventory = LineCollector(**settings)
    settings["source"] = str(inventory.root)
    with tempfile.TemporaryDirectory(prefix="peaches-script-coverage-") as directory:
        request = Path(directory) / "request.json"
        receipt = Path(directory) / "coverage.json"
        request.write_text(json.dumps({
            "script": str(script), "script_sha256": script_sha256,
            "arguments": list(arguments), "settings": settings,
        }), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-m", "peaches._coverage_worker", str(request), str(receipt)],
            check=False, timeout=timeout,
        )
        if not script.is_file() or hashlib.sha256(script.read_bytes()).hexdigest() != script_sha256:
            raise ValueError(f"Coverage script changed during measurement: {script}")
        result.check_returncode()
        try:
            report = LineCoverage.from_dict(json.loads(receipt.read_text(encoding="utf-8")))
        except (OSError, KeyError, TypeError, ValueError) as error:
            raise ValueError("Script did not produce a complete line coverage report") from error
    return inventory.report().merge(report)
