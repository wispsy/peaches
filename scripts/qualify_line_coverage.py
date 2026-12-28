"""Compare wheel-installed worker line records with coverage.py."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from peaches.coverage import LineCoverage, collect_script_coverage


def qualify_branch_corpus(reference):
    with tempfile.TemporaryDirectory(prefix="peaches-branch-coverage-") as directory:
        root = Path(directory)
        source = root / "src"
        source.mkdir()
        subject = source / "subject.py"
        subject.write_text(
            "def exercise(items, flag):\n"
            "    total = 0\n"
            "    for value in items:\n"
            "        if value < 0:\n"
            "            continue\n"
            "        if value == 0:\n"
            "            break\n"
            "        total += value\n"
            "    else:\n"
            "        total += 10\n"
            "    try:\n"
            "        if flag:\n"
            "            raise ValueError()\n"
            "        return total\n"
            "    except ValueError:\n"
            "        return -total\n"
            "    finally:\n"
            "        observed.append(total)\n"
            "\ndef relaxed(flag):\n"
            "    if flag:  # pragma: no branch\n"
            "        return 1\n"
            "    return 0\n"
            "\nobserved = []\n",
            encoding="utf-8",
        )
        driver = root / "drive.py"
        selected = (
            "import runpy\n"
            f"s = runpy.run_path({str(subject)!r})\n"
            "assert s['exercise']([-1, 2], False) == 12\n"
            "assert s['relaxed'](True) == 1\n"
        )
        partial_arcs = [[3, 4], [3, 10], [4, 5], [4, 6], [6, 8], [12, 14], [21, 22]]
        additional_arcs = [[6, 7], [12, 13]]
        for extra, executed, missing in (
            ("", partial_arcs, additional_arcs),
            ("assert s['exercise']([0], True) == 0\n", sorted(partial_arcs + additional_arcs), []),
        ):
            driver.write_text(selected + extra, encoding="utf-8")
            subprocess.run(
                [*reference, "run", "--branch", "--source", "src", str(driver)],
                cwd=root, timeout=30, check=True,
            )
            subprocess.run(
                [*reference, "json", "-o", "reference.json"],
                cwd=root, timeout=30, check=True,
            )
            (baseline,) = json.loads((root / "reference.json").read_text(encoding="utf-8"))["files"].values()
            assert baseline["executed_branches"] == executed
            assert baseline["missing_branches"] == missing
            assert 23 in baseline["missing_lines"]
            (measured,) = collect_script_coverage(driver, source).files
            assert list(measured.executed) == baseline["executed_lines"]
            assert list(measured.missing) == baseline["missing_lines"]
        print("Reference branch transitions and Peaches line sets matched both selected paths.")


def qualify_boundaries(reference):
    with tempfile.TemporaryDirectory(prefix="peaches-coverage-") as directory:
        root = Path(directory)
        source, tests = root / "src", root / "tests"
        source.mkdir()
        tests.mkdir()
        (source / "subject.py").write_text(
            "def choose(flag):\n"
            "    if flag:\n"
            "        result = 1\n"
            "    else:\n"
            "        result = 2\n"
            "    if flag:  # pragma: no branch\n"
            "        return result\n"
            "    return 0\n",
            encoding="utf-8",
        )
        (source / "child.py").write_text("value = 2\nprint(value)\n", encoding="utf-8")
        (tests / "test_subject.py").write_text(
            "import os\nimport subprocess\nimport sys\nimport unittest\n"
            "from pathlib import Path\n"
            "root = Path(__file__).resolve().parents[1]\n"
            "sys.path.insert(0, str(root / 'src'))\n"
            "from subject import choose\n"
            "class Sample(unittest.TestCase):\n"
            "    def test_selected_branch_and_child(self):\n"
            "        self.assertEqual(choose(True), 1)\n"
            "        command = [sys.executable, '-I']\n"
            "        if os.environ.get('PEACHES_REFERENCE_COVERAGE') == '1':\n"
            "            command += ['-m', 'coverage', 'run']\n"
            "        result = subprocess.check_output(\n"
            "            [*command, str(root / 'src/child.py')], cwd=root, text=True\n"
            "        )\n"
            "        self.assertEqual(result.strip(), '2')\n",
            encoding="utf-8",
        )
        (root / ".coveragerc").write_text(
            "[run]\nsource = src\nbranch = true\nparallel = true\n", encoding="utf-8",
        )
        reference_env = os.environ | {"PEACHES_REFERENCE_COVERAGE": "1"}
        subprocess.run(
            [*reference, "run", "-m", "unittest", "discover", "-s", "tests"],
            cwd=root, env=reference_env, check=True, timeout=30,
        )
        subprocess.run([*reference, "combine"], cwd=root, check=True, timeout=30)
        subprocess.run(
            [*reference, "json", "-o", "reference.json"], cwd=root, check=True, timeout=30,
        )
        report = json.loads((root / "reference.json").read_text())["files"]
        baseline = {Path(path).name: record for path, record in report.items()}
        assert baseline["subject.py"]["executed_branches"] == [[2, 3], [6, 7]]
        assert baseline["subject.py"]["missing_branches"] == [[2, 5]]
        assert baseline["child.py"]["executed_lines"] == [1, 2]

        command = [
            sys.executable, "-I", "-m", "peaches", "test", "tests",
            "--coverage-source", "src", "--json",
        ]
        worker_env = os.environ | {"PEACHES_REFERENCE_COVERAGE": "0"}
        repeated = []
        for _ in range(2):
            result = subprocess.run(
                command, cwd=root, env=worker_env, check=True, capture_output=True, timeout=30,
            )
            repeated.append(json.loads(result.stdout)["coverage"])
        coverage, replay = repeated
        assert coverage == replay
        assert coverage["kind"] == "line" and coverage["process_scope"] == "worker-only"
        files = {file["path"]: file for file in coverage["files"]}
        assert files["subject.py"]["executed"] == baseline["subject.py"]["executed_lines"]
        assert files["subject.py"]["missing"] == baseline["subject.py"]["missing_lines"]
        assert files["child.py"]["executed"] == [] and files["child.py"]["missing"] == [1, 2]
        child = collect_script_coverage(source / "child.py", source)
        combined = LineCoverage.from_dict(coverage).merge(child)
        for file in combined.files:
            assert list(file.executed) == baseline[file.path]["executed_lines"]
            assert list(file.missing) == baseline[file.path]["missing_lines"]
        for option, value in (("--coverage-kind", "branch"), ("--coverage-process-scope", "process-tree")):
            rejected = subprocess.run(
                [*command, option, value], cwd=root, env=worker_env,
                capture_output=True, check=False, text=True, timeout=30,
            )
            assert rejected.returncode == 2 and "Unsupported coverage" in rejected.stderr
        print("Repeated worker reports and explicitly collected child lines matched coverage.py.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--coverage-python", type=Path, default=Path(sys.executable))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--boundaries", action="store_true", help="Compare branch and process scope")
    mode.add_argument("--branch-corpus", action="store_true", help="Qualify reference source branch arcs")
    args = parser.parse_args()
    reference = [str(args.coverage_python.absolute()), "-m", "coverage"]
    if args.boundaries:
        qualify_boundaries(reference)
        return
    if args.branch_corpus:
        qualify_branch_corpus(reference)
        return
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        src, tests = root / "src", root / "tests"
        src.mkdir()
        tests.mkdir()
        (src / "subject.py").write_text(
            '"""A module docstring.\nWith a continuation.\n"""\n'
            "def choose(flag):\n"
            "    if (\n        flag\n    ):\n"
            "        return (\n            1\n        )\n"
            "    return 0\n\ndef unused():\n"
            '    """A function docstring."""\n    return -1\n'
            "\nclass Contract:\n"
            "    field: int\n"
            "    other: str = 'assigned'\n"
            "    def placeholder(self):\n        ...\n"
            "    @property\n    def inline(self) -> str: ...\n"
            "    async def typed(self, value: int) -> int: ...\n"
            "fixture_loaded = True\n",
            encoding="utf-8",
        )
        (src / "unimported.py").write_text("unreached = 42\n", encoding="utf-8")
        (src / "parenthesized.py").write_text(
            "def single_line():\n    (...)\n"
            "def multi_line():\n    (\n        ...\n    )\n"
            "def inline(): (...)\n",
            encoding="utf-8",
        )
        (src / "excluded.py").write_text("excluded = 3\n", encoding="utf-8")
        (src / "type_checks.py").write_text(
            "import typing\nfrom typing import TYPE_CHECKING, TYPE_CHECKING as ALIAS\n"
            "if TYPE_CHECKING:\n    from json import JSONDecoder\n"
            "else:\n    choice = 1\n"
            "if typing.TYPE_CHECKING: from pathlib import Path\n"
            "if ALIAS:\n    from types import TracebackType\n"
            "def nested():\n"
            "    if TYPE_CHECKING:\n        from collections import OrderedDict\n"
            "    if TYPE_CHECKING or ALIAS:\n        return 0\n"
            "    return choice\n",
            encoding="utf-8",
        )
        (src / "plain_definitions.py").write_text(
            "async def hidden(\n    value,  # pragma: no cover\n):\n"
            "    # Exclude the whole function.\n    return value\n"
            "class Hidden(\n    object,\n):  # omit in qualification\n"
            "    # Exclude the whole class.\n    field = 2\n"
            "def plain_visible(\n    enabled,\n):\n"
            "    if enabled:  # pragma: no cover\n"
            "        def nested(\n            argument,\n        ):\n"
            "            # Inherit the outer exclusion.\n            return argument\n"
            "        return nested(0)\n"
            "    return 4\n"
            "def partial(\n    value,\n):\n    return value  # pragma: no cover\n",
            encoding="utf-8",
        )
        (src / "decorated.py").write_text(
            "def identity(decorated):\n    return decorated\n"
            "@(\n    identity\n)\n@identity\n"
            "def omitted(\n    value,\n):  # pragma: no cover\n"
            "    # Entire definition is excluded.\n    return value\n"
            "@identity  # omit in qualification\n"
            "# The next decorator spans multiple lines.\n"
            "@(\n    identity\n)\n"
            "class Hidden:\n    def method(self):\n        return 2\n"
            "@identity\ndef visible():\n    return 3\n",
            encoding="utf-8",
        )
        (src / "match_cases.py").write_text(
            "def choose_match(value, guard):\n"
            "    match value:\n"
            "        case 0:\n            return 0\n"
            "        case [element]:\n            return element  # pragma: no cover\n"
            "        case _ if guard:\n            return 1  # omit in qualification\n"
            "        case (\n            1 | _\n        ):\n"
            "            return 2  # pragma: no cover\n"
            "def partial(value):\n"
            "    match value:\n"
            "        case captured:\n"
            "            result = captured  # pragma: no cover\n"
            "            return result\n",
            encoding="utf-8",
        )
        (src / "pragmas.py").write_text(
            "def suite(flag):\n"
            "    if (\n        flag  # pragma: no cover\n    ):\n"
            "        return 1\n"
            "    else:\n        return 2\n"
            "def optional(flag):\n"
            "    if flag:  # pragma: no branch\n        return 3\n"
            "    return 4\n"
            "def default(): # omit in qualification\n"
            "    return 5\n"
            "class Subject:\n"
            "    @property\n"
            "    def debug(self):  # pragma: no cover\n"
            "        return 6\n"
            "def thread_only(seen):\n"
            "    seen.append(7)\n",
            encoding="utf-8",
        )
        (root / "exercise.py").write_text(
            "import sys\nimport threading\nfrom pathlib import Path\n"
            "sys.path.insert(0, str(Path(__file__).resolve().parent / 'src'))\n"
            "from subject import choose\n"
            "from type_checks import nested\n"
            "from decorated import visible\n"
            "from parenthesized import single_line, multi_line, inline\n"
            "from plain_definitions import plain_visible\n"
            "from match_cases import choose_match, partial\n"
            "from pragmas import optional, suite, thread_only\n"
            "def exercise():\n"
            "    assert choose(True) == 1\n"
            "    assert visible() == 3\n"
            "    assert nested() == 1\n"
            "    assert single_line() is multi_line() is inline() is None\n"
            "    assert plain_visible(False) == 4\n"
            "    assert choose_match(0, False) == 0\n"
            "    assert choose_match(2, False) == 2\n"
            "    assert partial(3) == 3\n"
            "    assert suite(False) == 2\n"
            "    assert optional(True) == 3\n"
            "    seen = []\n"
            "    thread = threading.Thread(target=thread_only, args=(seen,))\n"
            "    thread.start()\n"
            "    thread.join()\n"
            "    assert seen == [7]\n",
            encoding="utf-8",
        )
        native = root / "native"
        native.mkdir()
        load = (
            "import runpy\nfrom pathlib import Path\n"
            "exercise = runpy.run_path(str(Path(__file__).parents[1] / 'exercise.py'))['exercise']\n"
        )
        (tests / "test_suite.py").write_text(
            load + "import unittest\n"
            "class Sample(unittest.TestCase):\n"
            "    def test_selected(self): exercise()\n",
            encoding="utf-8",
        )
        (native / "test_suite.py").write_text(
            load + "def test_selected(): exercise()\n",
            encoding="utf-8",
        )
        (root / ".coveragerc").write_text(
            "[run]\nsource = src\nomit = */excluded.py\n"
            "[report]\nomit = */excluded.py\nexclude_also = omit in qualification\n",
            encoding="utf-8",
        )
        subprocess.run(
            [*reference, "run", "-m", "unittest", "discover", "-s", "tests"],
            cwd=root,
            check=True,
            timeout=30,
        )
        subprocess.run(
            [*reference, "json", "-o", "reference.json"],
            cwd=root,
            check=True,
            timeout=30,
        )
        expected = {
            Path(path).relative_to("src").as_posix(): (
                data["executed_lines"],
                data["missing_lines"],
                data["excluded_lines"] if Path(path).name in {
                    "decorated.py", "match_cases.py", "parenthesized.py", "plain_definitions.py",
                    "pragmas.py", "subject.py", "type_checks.py",
                } else [],
            )
            for path, data in json.loads((root / "reference.json").read_text())[
                "files"
            ].items()
        }
        reports = {}
        for backend, directory in (("unittest", tests), ("native", native)):
            for _ in range(2):
                result = subprocess.run(
                    [
                        sys.executable, "-I", "-m", "peaches", "test", str(directory),
                        "--backend", backend, "--coverage-source", "src",
                        "--coverage-exclude", "excluded.py",
                        "--coverage-exclude-line", "omit in qualification",
                        "--coverage-threads", "--json",
                    ],
                    cwd=root, check=True, capture_output=True, timeout=30,
                )
                report = json.loads(result.stdout)
                coverage = report["coverage"]
                if report["counts"]["passed"] != 1 or coverage["scope"] != "joined-threads":
                    raise SystemExit(f"{backend} did not complete the joined-thread fixture")
                actual = {
                    file["path"]: (file["executed"], file["missing"], file["excluded"])
                    for file in coverage["files"]
                }
                if actual != expected:
                    raise SystemExit(
                        f"{backend} line records differ\ncoverage.py: {expected}\nPeaches: {actual}"
                    )
                if reports.setdefault(backend, coverage) != coverage:
                    raise SystemExit(f"{backend} changed its coverage report on replay")
        if reports["unittest"] != reports["native"]:
            raise SystemExit("Peaches worker backends produced different coverage records")
        version = subprocess.check_output(
            [*reference, "--version"], cwd=root, timeout=30, text=True
        )
        print(
            f"{version.splitlines()[0]} matched both worker backends across "
            f"{len(actual)} files and {coverage['statements']} lines on repeated runs"
        )


if __name__ == "__main__":
    main()
