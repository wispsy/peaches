"""Compare the supported Ruff overlap and time CLI adoption workflows."""

import argparse
import json
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from peaches import BUILTIN_RULES, lint

_CASES = {
    "ordinary": "x = 1  \n",
    "unicode": "é = 1\t\n",
    "blank": "\t\n",
    "multiline_string": 'x = """first  \nsecond  \n"""\n',
    "ruff_noqa": "x = 1  # noqa: W291  \n",
    "function_global": "def run():\n    global counter\n",
}


def _compare(ruff: str) -> dict:
    cases = {}
    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / "fixture.py"
        for name, text in _CASES.items():
            path.write_bytes(text.encode("utf-8"))
            peaches = lint(path, rules=BUILTIN_RULES).files[0].diagnostics
            result = subprocess.run(
                [
                    ruff,
                    "check",
                    "--isolated",
                    "--no-cache",
                    "--select",
                    "W291,W293",
                    "--output-format",
                    "json",
                    str(path),
                ],
                capture_output=True,
                check=False,
                timeout=15,
            )
            if result.returncode not in (0, 1):
                raise RuntimeError(result.stderr.decode("utf-8", "replace"))
            cases[name] = {
                "peaches_utf8_byte_columns": [
                    [
                        item.code,
                        item.span.start.line,
                        item.span.start.byte_column,
                        item.span.end.byte_column,
                        [edit.safety for edit in item.edits],
                    ]
                    for item in peaches
                ],
                "ruff_one_based_character_columns": [
                    [
                        item["code"],
                        item["location"]["row"],
                        item["location"]["column"],
                        item["end_location"]["column"],
                        item["fix"]["applicability"],
                    ]
                    for item in json.loads(result.stdout)
                ],
            }
    return cases


def _measure(arguments: list[str], samples: int) -> dict:
    times = []
    count = None
    for _ in range(samples):
        start = time.perf_counter()
        result = subprocess.run(
            [sys.executable, "-m", "peaches", *arguments, "--json"],
            capture_output=True,
            check=False,
            timeout=60,
        )
        times.append((time.perf_counter() - start) * 1000)
        if result.returncode not in (0, 1):
            raise RuntimeError(result.stderr.decode("utf-8", "replace"))
        count = len(json.loads(result.stdout)["files"])
    return {
        "files": count,
        "median_ms": round(statistics.median(times), 1),
        "min_ms": round(min(times), 1),
        "max_ms": round(max(times), 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ruff", default="ruff")
    parser.add_argument("--samples", type=int, default=9)
    parser.add_argument(
        "--project",
        action="append",
        nargs=3,
        required=True,
        metavar=("NAME", "SOURCE_ROOT", "CHANGED_FILE"),
    )
    args = parser.parse_args()
    if args.samples < 1:
        parser.error("--samples must be positive")
    results = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "ruff": subprocess.check_output(
            [args.ruff, "--version"], text=True, timeout=15
        ).strip(),
        "samples": args.samples,
        "differential": _compare(args.ruff),
        "benchmarks": {},
    }
    for name, root, changed in args.project:
        results["benchmarks"][name] = {
            "full_lint": _measure(["lint", root], args.samples),
            "changed_file_lint": _measure(
                ["lint", str(Path(root) / changed)], args.samples
            ),
            "full_arch": _measure(["arch", "--source-root", root], args.samples),
        }
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
