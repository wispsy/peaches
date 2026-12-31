"""Select and record Peaches qualification tests for reviewed changes."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GROUPS = {
    "invariant": ("test_assessment", "test_checker"),
    "advice": ("test_advice", "test_reports", "test_verification"),
}
PATH_GROUPS = {
    "docs/reasoning.md": ("advice",),
    "src/peaches/advice.py": ("advice",),
    "tests/test_advice.py": ("advice",),
    "tests/test_assessment.py": ("invariant", "advice"),
}
SHARED = (
    "src/peaches/analysis.py", "src/peaches/bindings.py", "src/peaches/flow.py",
    "src/peaches/assessment.py", "src/peaches/testing/", "src/peaches/coverage",
    "src/peaches/verification.py", "src/peaches/cli.py",
)


def select(paths, level):
    paths = sorted(set(paths))
    groups = {"invariant"}
    reasons = {}
    for path in paths:
        if path in PATH_GROUPS:
            groups.update(PATH_GROUPS[path])
        else:
            reasons[path] = "shared analysis or execution" if any(
                path.startswith(entry) for entry in SHARED
            ) else "unmapped change"

    full = level == "checkpoint" or not paths or bool(reasons)
    return {
        "requested": level,
        "effective": "all" if full else level,
        "paths": paths,
        "fallback_paths": reasons,
        "groups": ["all"] if full else sorted(groups),
        "selectors": [] if full else sorted({
            f"{module}.*" for group in groups for module in GROUPS[group]
        }),
    }


def run_tests(selectors, *, list_only=False):
    command = [sys.executable, "-m", "peaches", "test", str(ROOT / "tests"),
               "--timeout", "120", "--json"]
    for pattern in selectors:
        command.extend(("--select", pattern))
    if list_only:
        command.append("--list")
    result = subprocess.run(command, cwd=ROOT, capture_output=True, check=False)
    if result.stderr:
        sys.stderr.buffer.write(result.stderr)
    if not result.stdout:
        raise SystemExit(result.returncode or 1)
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("level", choices=("task", "batch", "checkpoint"))
    parser.add_argument("paths", nargs="*")
    parser.add_argument("--base", help="Use the tree diff from this commit to HEAD")
    parser.add_argument("--output", type=Path)
    args = parser.parse_intermixed_args()
    if args.base and args.paths:
        parser.error("use explicit paths or --base")
    if args.base:
        diff = subprocess.check_output(
            ["git", "diff", "--name-only", "--no-renames", "-z",
             args.base, "HEAD", "--"], cwd=ROOT,
        )
        paths = diff.decode("utf-8", errors="surrogateescape").split("\0")[:-1]
    else:
        paths = args.paths
    plan = select(paths, args.level)
    discovered = run_tests(plan["selectors"], list_only=True)
    ids = discovered["test_ids"]
    if (
        not discovered["passed"] or not ids
        or any(not any(test.startswith(pattern[:-1]) for test in ids)
               for pattern in plan["selectors"])
    ):
        parser.exit(1, "Peaches qualification selected an empty or incomplete test inventory\n")
    report = run_tests(plan["selectors"])
    success = (
        report["passed"] and ids == report["test_ids"]
        and sum(report["counts"].values()) == len(ids)
    )
    receipt = {"schema": 1, **plan, "passed": success, "tests": report}
    encoded = json.dumps(receipt, indent=2) + "\n"
    if args.output:
        args.output.write_text(encoded, encoding="utf-8")
    else:
        print(encoded, end="")
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
