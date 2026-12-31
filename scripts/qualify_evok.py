"""Compare pytest and Peaches against disposable copies of an Evok snapshot."""

import argparse
import ast
import json
import shutil
import subprocess
import tempfile
from collections import Counter
from itertools import accumulate
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

_CONTROL = """\
import subprocess
import sys
from pathlib import Path
import pytest

@pytest.fixture
def resource(tmp_path, monkeypatch):
    monkeypatch.setenv("PEACHES_PARITY_CONTROL", "held")
    yield tmp_path
    Path(__file__).with_name("cleaned").write_text("released", encoding="utf-8")

def test_deliberate_failure(resource, capsys):
    print("captured")
    assert capsys.readouterr().out == "captured\\n"
    assert False, "intentional qualification failure"

@pytest.fixture
def setup_dependency():
    yield
    Path(__file__).with_name("setup-dependency-cleaned").write_text("released", encoding="utf-8")

@pytest.fixture
def bad_setup(setup_dependency):
    raise RuntimeError("intentional setup failure")

def test_setup_failure(bad_setup):
    Path(__file__).with_name("unexpected-body").touch()

@pytest.fixture
def bad_teardown():
    yield
    Path(__file__).with_name("teardown-reached").write_text("released", encoding="utf-8")
    raise RuntimeError("intentional teardown failure")

def test_teardown_failure(bad_teardown):
    pass

def test_subprocess_failure():
    subprocess.run([sys.executable, "-I", "-c", "raise SystemExit(7)"], check=True)

def test_remaining_case():
    Path(__file__).with_name("remaining-case").write_text("released", encoding="utf-8")

def test_conditional_skip():
    pytest.skip("intentional qualification skip")
"""

_CONTROL_MARKERS = ("cleaned", "setup-dependency-cleaned", "teardown-reached", "remaining-case")


def _exclude_case(project: Path, selection: str) -> None:
    filename, separator, name = selection.partition("::")
    relative = PurePosixPath(filename)
    if (
        not separator or not name.isidentifier() or not name.startswith("test_")
        or relative.parts[:1] != ("tests",) or ".." in relative.parts
        or relative.suffix != ".py" or "\\" in filename or ":" in filename
    ):
        raise ValueError(f"Expected tests/path.py::test_name, got {selection!r}")
    path = project.joinpath(*relative.parts)
    original = path.read_bytes()
    tree = ast.parse(original, filename=str(path))
    cases = [
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    ]
    if len(cases) != 1:
        raise ValueError(f"Expected exactly one case for {selection!r}")
    case = cases[0]
    first = min((decorator.lineno for decorator in case.decorator_list), default=case.lineno)
    lines = original.splitlines(keepends=True)
    del lines[first - 1:case.end_lineno]
    path.write_bytes(b"".join(lines))


def _convert(path: Path) -> None:
    source = path.read_bytes()
    tree = ast.parse(source.decode("utf-8"), filename=str(path))
    offsets = list(accumulate(map(len, source.splitlines(keepends=True)), initial=0))
    changes = []
    for node in ast.walk(tree):
        replacement = None
        if isinstance(node, ast.Import) and any(
            alias.name == "pytest" for alias in node.names
        ):
            if len(node.names) != 1 or node.names[0].asname is not None:
                raise ValueError(f"Unsupported pytest import in {path}")
            replacement = b"import peaches.testing as pt"
        elif isinstance(node, ast.Attribute):
            qualifier = ast.unparse(node)
            replacement = {
                "pytest.fixture": b"pt.fixture",
                "pytest.raises": b"pt.raises",
                "pytest.mark.parametrize": b"pt.parametrize",
            }.get(qualifier)
        elif (
            isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
            and ast.unparse(node.value.func) == "pytest.skip"
            and len(node.value.args) == 1 and not node.value.keywords
        ):
            node = node.value.func
            replacement = b"raise __import__('unittest').SkipTest"
        if replacement is not None:
            start = offsets[node.lineno - 1] + node.col_offset
            end = offsets[node.end_lineno - 1] + node.end_col_offset
            changes.append((start, end, replacement))
    for start, end, replacement in sorted(changes, reverse=True):
        source = source[:start] + replacement + source[end:]
    converted = ast.parse(source, filename=str(path))
    if any(
        (isinstance(node, ast.Name) and node.id == "pytest")
        or (
            isinstance(node, ast.ImportFrom)
            and (node.module or "").split(".")[0] == "pytest"
        )
        or (
            isinstance(node, ast.Import)
            and any(alias.name.split(".")[0] == "pytest" for alias in node.names)
        )
        for node in ast.walk(converted)
    ):
        raise ValueError(f"Unsupported pytest usage in {path}")
    path.write_bytes(source)


def _run(
    python: Path, module: str, args: list[str], cwd: Path, expected: int = 0
) -> str:
    result = subprocess.run(
        [str(python), "-I", "-m", module, *args],
        cwd=cwd,
        capture_output=True,
        check=False,
        text=True,
        encoding="utf-8",
        timeout=180,
    )
    if result.returncode != expected:
        output = result.stdout
        if module == "peaches" and "--json" in args:
            try:
                report = json.loads(output)
            except json.JSONDecodeError:
                pass
            else:
                problems = [
                    event["detail"] or event["test_id"]
                    for event in report["events"]
                    if event["outcome"] in ("failure", "error", "unexpected_success")
                ]
                output = "\n".join(
                    part for part in (report["problem"], *problems) if part
                )
        raise RuntimeError(
            f"{module} exited {result.returncode}, expected {expected}\n{output}\n{result.stderr}"
        )
    return result.stdout


def _reference(python: Path, project: Path, directory: str, xml: Path, expected: int):
    common = [directory, "-q", "-p", "no:cacheprovider", "-o", "pythonpath="]
    listing = _run(python, "pytest", [*common, "--collect-only"], project)
    collected = []
    for line in listing.splitlines():
        path, separator, name = line.partition("::")
        if separator and path.startswith(f"{directory}/"):
            parts = PurePosixPath(path).relative_to(directory).with_suffix("").parts
            collected.append(".".join((*parts, name)))
    _run(python, "pytest", [*common, f"--junitxml={xml}"], project, expected)
    outcomes = []
    for case in ElementTree.parse(xml).iter("testcase"):
        module = case.attrib["classname"].removeprefix(f"{directory}.")
        failure = any(case.find(kind) is not None for kind in ("failure", "error"))
        outcome = (
            "failed"
            if failure
            else "skipped"
            if case.find("skipped") is not None
            else "passed"
        )
        outcomes.append((f"{module}.{case.attrib['name']}", outcome))
    return Counter(collected), Counter(outcomes)


def _native(python: Path, project: Path, directory: str, expected: int):
    common = ["test", directory, "--backend", "native", "--json"]
    listing = json.loads(_run(python, "peaches", [*common, "--list"], project))
    report = json.loads(_run(python, "peaches", common, project, expected))
    if report["problem"] or report["incomplete_test_ids"]:
        raise RuntimeError(f"{directory} did not account for every selected test")
    return Counter(listing["test_ids"]), Counter(
        (
            event["test_id"],
            "failed" if event["outcome"] in ("failure", "error") else event["outcome"],
        )
        for event in report["events"]
        if event["kind"] == "test_finished"
    )


def _compare(
    pytest_python: Path, native_python: Path, root: Path, directory: str, expected: int
):
    reference, native = root / "reference", root / "native"
    collect_ref, outcomes_ref = _reference(
        pytest_python, reference, directory, root / f"{directory}.xml", expected
    )
    collect_native, outcomes_native = _native(
        native_python, native, directory, expected
    )
    for label, original, migrated in (
        ("collection", collect_ref, collect_native),
        ("outcomes", outcomes_ref, outcomes_native),
    ):
        if not original or original != migrated:
            raise RuntimeError(
                f"{directory} {label} differ\n"
                f"pytest only: {dict(original - migrated)}\n"
                f"Peaches only: {dict(migrated - original)}"
            )
    return sum(collect_ref.values())


def _compare_line_coverage(
    pytest_python: Path, native_python: Path, root: Path
) -> None:
    output = root / "reference-coverage.json"
    _run(
        pytest_python,
        "pytest",
        [
            "tests",
            "-q",
            "-p",
            "no:cacheprovider",
            "-o",
            "pythonpath=",
            "--cov=evok",
            f"--cov-report=json:{output}",
        ],
        root / "reference",
    )
    package = subprocess.check_output(
        [
            str(native_python),
            "-I",
            "-c",
            "import evok; from pathlib import Path; print(Path(evok.__file__).parent)",
        ],
        cwd=root / "native",
        timeout=30,
        text=True,
    ).strip()
    report = json.loads(
        _run(
            native_python,
            "peaches",
            [
                "test",
                "tests",
                "--backend",
                "native",
                "--timeout",
                "120",
                "--json",
                "--coverage-source",
                package,
            ],
            root / "native",
            0,
        )
    )
    actual = {
        file["path"]: (file["executed"], file["missing"])
        for file in report["coverage"]["files"]
    }
    expected = {}
    for path, file in json.loads(output.read_bytes())["files"].items():
        parts = PurePosixPath(path).parts
        name = PurePosixPath(*parts[parts.index("evok") + 1 :]).as_posix()
        expected[name] = (file["executed_lines"], file["missing_lines"])
    if actual != expected:
        different = [
            key
            for key in sorted(expected.keys() | actual.keys())
            if actual.get(key) != expected.get(key)
        ]
        raise RuntimeError(f"Line coverage differs in {', '.join(different)}")
    print(
        f"Matched {len(actual)} file line sets against pytest-cov "
        f"({report['coverage']['covered']}/{report['coverage']['statements']})"
    )


def _verify_installation(python: Path, cwd: Path) -> None:
    subprocess.run(
        [
            str(python), "-I", "-c",
            (
                "from importlib.metadata import distribution; from importlib.util import find_spec; "
                "from pathlib import Path; "
                "packages = {'evok': 'evok', 'evok-build': 'evok_build'}; "
                "assert all(Path(find_spec(mod).origin).resolve() == "
                "Path(distribution(dist).locate_file(f'{mod}/__init__.py')).resolve() "
                "for dist, mod in packages.items()), 'Expected wheel-installed Evok and Evok Build'"
            ),
        ],
        cwd=cwd, timeout=30, check=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="Pinned Evok source tree")
    parser.add_argument(
        "--pytest-python", type=Path, required=True, help="Reference interpreter"
    )
    parser.add_argument(
        "--native-python",
        type=Path,
        required=True,
        help="Interpreter with Peaches and Evok installed",
    )
    parser.add_argument(
        "--line-coverage", action="store_true", help="Also compare with pytest-cov"
    )
    parser.add_argument(
        "--exclude-case", action="append", default=[], metavar="PATH::TEST",
        help="Omit a named test using unsupported pytest features from both disposable copies",
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="peaches-evok-") as directory:
        root = Path(directory)
        for kind in ("reference", "native"):
            project = root / kind
            shutil.copytree(
                args.snapshot,
                project,
                ignore=shutil.ignore_patterns(
                    ".git", ".venv", "__pycache__", ".pytest_cache", "dist"
                ),
            )
            (project / "control").mkdir()
            (project / "control" / "test_control.py").write_text(
                _CONTROL, encoding="utf-8"
            )
            for selection in args.exclude_case:
                _exclude_case(project, selection)
        for selection in args.exclude_case:
            print(f"Excluded from both runners: {selection}", flush=True)
        for directory_name in ("tests", "control"):
            for path in (root / "native" / directory_name).rglob("*.py"):
                _convert(path)
        pytest_python, native_python = (
            args.pytest_python.absolute(),
            args.native_python.absolute(),
        )
        _verify_installation(pytest_python, root / "reference")
        _verify_installation(native_python, root / "native")
        cases = _compare(pytest_python, native_python, root, "tests", 0)
        controls = _compare(pytest_python, native_python, root, "control", 1)
        if args.line_coverage:
            _compare_line_coverage(pytest_python, native_python, root)
        for kind in ("reference", "native"):
            control = root / kind / "control"
            for name in _CONTROL_MARKERS:
                marker = control / name
                if not marker.is_file() or marker.read_text(encoding="utf-8") != "released":
                    raise RuntimeError(f"{kind} did not complete control step {name}")
            if (control / "unexpected-body").exists():
                raise RuntimeError(f"{kind} ran a test body after a failed setup")
    print(
        f"Matched {cases} Evok cases and {controls} test-runner controls"
    )


if __name__ == "__main__":
    main()
