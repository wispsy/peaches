"""Measure worker, branch-reference, and explicit child coverage boundaries."""

import argparse
import ast
import json
import os
import subprocess
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

from peaches.coverage import collect_script_coverage
from peaches.testing import run_tests

_SYNTHETIC = """def choose(flag):
    if flag:
        return 1
    return 2
"""
_TEST = """import subprocess
import sys
import unittest
import time
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "src"))

def test_workload():
    if (root / "interrupt").exists():
        time.sleep(10)
    {parent}
    subprocess.run([sys.executable, "-I", str(root / "src/child.py")], cwd=root, check=True)

class WorkerTest(unittest.TestCase):
    def test_workload(self):
        test_workload()
"""


def evok_subject(required):
    from evok import requirements

    assert version("evok") == required
    text = Path(requirements.__file__).read_text(encoding="utf-8")
    nodes = ast.parse(text).body
    pattern = next(
        node for node in nodes
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "_NAME" for target in node.targets)
    )
    canonical = next(node for node in nodes if isinstance(node, ast.FunctionDef) and node.name == "canonical_name")
    return "import re\n" + ast.get_source_segment(text, pattern) + "\n\n" + ast.get_source_segment(text, canonical) + "\n"


def reference_report(root, mode, script):
    env = os.environ | {"COVERAGE_FILE": str(root / f".coverage-{mode}")}
    command = [sys.executable, "-I", "-m", "coverage"]
    scripts = [script]
    parallel = []
    if mode == "combined":
        scripts.append(root / "src/child.py")
        parallel.append("--parallel-mode")
    for program in scripts:
        subprocess.run(
            [*command, "run", "--branch", "--source", "src", *parallel, str(program)],
            cwd=root, env=env, capture_output=True, check=True, timeout=40,
        )
    if parallel:
        subprocess.run([*command, "combine"], cwd=root, env=env, capture_output=True, check=True, timeout=40)
    output = root / f"{mode}.json"
    subprocess.run([*command, "json", "-o", str(output)], cwd=root, env=env, capture_output=True, check=True, timeout=40)
    report = json.loads(output.read_bytes())
    assert report["meta"]["version"] == "7.17.2"
    return {Path(path).name: row for path, row in report["files"].items()}


def line_sets(report):
    return {path: (row["executed_lines"], row["missing_lines"]) for path, row in sorted(report.items())}


def collected_lines(report):
    return {row.path: (list(row.executed), list(row.missing)) for row in report.files}


def interrupt(event):
    if event.kind == "test_started":
        raise KeyboardInterrupt


def measure(subject, parent, child):
    with tempfile.TemporaryDirectory(prefix="peaches-coverage-workers-") as directory:
        root = Path(directory)
        source = root / "src"
        tests = root / "tests"
        source.mkdir()
        tests.mkdir()
        child_program = source / "child.py"
        (source / "subject.py").write_bytes(subject.encode())
        child_program.write_bytes((
            "import sys\nfrom pathlib import Path\n"
            "sys.path.insert(0, str(Path(__file__).resolve().parent))\n"
            + child + "\n"
        ).encode())
        (tests / "test_worker.py").write_bytes(_TEST.format(parent=parent.replace("\n", "\n    ")).encode())

        prefix = "import sys\nsys.path.insert(0, 'src')\n"
        driver = root / "drive.py"
        driver.write_bytes((prefix + parent + "\n").encode())
        parent_only = reference_report(root, "parent", driver)
        combined = reference_report(root, "combined", driver)

        assert parent_only["child.py"]["executed_lines"] == []
        assert combined["child.py"]["executed_lines"]
        assert parent_only["subject.py"]["missing_branches"]
        assert set(map(tuple, parent_only["subject.py"]["executed_branches"])) < set(
            map(tuple, combined["subject.py"]["executed_branches"])
        )
        explicit_child = collect_script_coverage(child_program, source)
        workers = {}
        for backend in ("unittest", "native"):
            measurement = run_tests(tests, backend=backend, coverage_source=source)
            assert measurement.passed and measurement.coverage is not None, measurement.to_dict()
            assert collected_lines(measurement.coverage) == line_sets(parent_only), (
                backend, collected_lines(measurement.coverage), line_sets(parent_only)
            )
            assert collected_lines(measurement.coverage.merge(explicit_child)) == line_sets(combined)
            repeat = run_tests(tests, backend=backend, coverage_source=source)
            assert repeat.coverage == measurement.coverage
            marker = root / "interrupt"
            marker.touch()
            stopped = run_tests(tests, backend=backend, coverage_source=source, on_event=interrupt)
            marker.unlink()
            assert stopped.exit_code == 130 and stopped.coverage is None
            assert stopped.incomplete_test_ids == stopped.test_ids and len(stopped.test_ids) == 1
            assert stopped.to_dict()["coverage_status"]["state"] == "interrupted"
            workers[backend] = {"replay": True, "explicit_child_lines_match": True, "interrupt_exit": 130}

        return {
            "reference_parent_lines": line_sets(parent_only),
            "reference_combined_lines": line_sets(combined),
            "reference_branches": {
                phase: {key: report["subject.py"][key] for key in ("executed_branches", "missing_branches")}
                for phase, report in (("parent", parent_only), ("combined", combined))
            },
            "workers": workers,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evok-release", help="Run the installed Evok requirement-name baseline at this version")
    args = parser.parse_args()
    results = {
        "synthetic": measure(
            _SYNTHETIC, "from subject import choose\nassert choose(True) == 1",
            "from subject import choose\nassert choose(False) == 2",
        ),
    }
    synthetic = results["synthetic"]["reference_branches"]
    assert synthetic == {
        "parent": {"executed_branches": [[2, 3]], "missing_branches": [[2, 4]]},
        "combined": {"executed_branches": [[2, 3], [2, 4]], "missing_branches": []},
    }
    if args.evok_release:
        parent = 'from subject import canonical_name\nassert canonical_name("DEMO_pkg") == "demo-pkg"'
        child = (
            "from subject import canonical_name\n"
            "try:\n"
            '    canonical_name("?", validate=True)\n'
            "except ValueError:\n"
            "    pass\n"
            "else:\n"
            '    raise AssertionError("expected invalid name")'
        )
        results["evok"] = measure(evok_subject(args.evok_release), parent, child)
    print(json.dumps({"schema": 1, "reference": "coverage.py 7.17.2", "evok_release": args.evok_release,
                      "results": results}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
