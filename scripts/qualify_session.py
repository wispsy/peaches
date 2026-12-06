"""Compare analysis session timing, allocations, and reports with an earlier source tree."""

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path
from time import perf_counter

_ANALYSE = """
import hashlib
import json
import sys
import tracemalloc
from time import perf_counter

from peaches import check_architecture, lint

command, config, measure = sys.argv[1:]
operation = lint if command == "lint" else check_architecture
if measure == "memory":
    tracemalloc.start()
start = perf_counter()
report = operation(source_roots=["src"], config=config or None)
milliseconds = (perf_counter() - start) * 1000
peak_bytes = tracemalloc.get_traced_memory()[1] if measure == "memory" else None
tracemalloc.stop()
digest = hashlib.sha256(json.dumps(report.to_dict()).encode()).hexdigest()
print(json.dumps([milliseconds, peak_bytes, digest]))
"""


def _fixture(root: Path) -> None:
    package = root / "src" / "sample"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "helper.py").write_text("raise RuntimeError('keep source inert')\n")
    functions = "".join(
        f"\ndef calculate_{index}(items):  \n    return [i * i for i in items]\n"
        for index in range(12)
    )
    for index in range(60):
        (package / f"module_{index:02}.py").write_text(
            "if enabled:\n    from sample import helper\n" + functions
        )
    (root / "policy.toml").write_text(
        "[tool.peaches.lint.severity]\n"
        'PCH001 = "warning"\n'
        "[[tool.peaches.architecture.deny]]\n"
        'from = "sample"\nto = "sample.helper"\n'
    )


def _run(root: Path, sources: Path, *args: str) -> bytes:
    return subprocess.check_output(
        [sys.executable, *args],
        cwd=root,
        env={**os.environ, "PYTHONPATH": str(sources)},
        timeout=120,
    )


def _summary(values: list[float]) -> dict:
    return {
        "median_ms": round(statistics.median(values), 1),
        "min_ms": round(min(values), 1),
        "max_ms": round(max(values), 1),
    }


def _compare(root: Path, revisions: tuple[Path, Path], samples: int) -> dict:
    before, current = revisions
    startup = ([], [])
    for sample in range(samples):
        for index in (0, 1) if sample % 2 == 0 else (1, 0):
            start = perf_counter()
            _run(root, revisions[index], "-m", "peaches", "--help")
            startup[index].append((perf_counter() - start) * 1000)
    results = {
        "startup": {"before": _summary(startup[0]), "current": _summary(startup[1])}
    }

    for command in ("lint", "arch"):
        for config in ("", "policy.toml"):
            label = f"{command} ({'configured' if config else 'default'})"
            times = ([], [])
            digests = set()
            for sample in range(samples):
                for index in (0, 1) if sample % 2 == 0 else (1, 0):
                    elapsed, _, digest = json.loads(
                        _run(
                            root,
                            revisions[index],
                            "-c",
                            _ANALYSE,
                            command,
                            config,
                            "time",
                        )
                    )
                    times[index].append(elapsed)
                    digests.add(digest)
            for name, sources, timings in zip(
                ("before", "current"), (before, current), times, strict=True
            ):
                _, peak, digest = json.loads(
                    _run(root, sources, "-c", _ANALYSE, command, config, "memory")
                )
                digests.add(digest)
                results.setdefault(label, {})[name] = {
                    **_summary(timings),
                    "peak_bytes": peak,
                }
            if len(digests) != 1:
                raise RuntimeError(f"Reports differ for {label}")
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-src", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=5)
    args = parser.parse_args()
    before = args.baseline_src.resolve()
    current = Path(__file__).resolve().parents[1] / "src"
    if not (before / "peaches" / "__init__.py").is_file():
        parser.error("--baseline-src must contain the earlier peaches package")
    if args.samples < 1:
        parser.error("--samples must be positive")
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        _fixture(root)
        results = _compare(root, (before, current), args.samples)
    print(
        json.dumps(
            {
                "platform": platform.platform(),
                "python": platform.python_version(),
                "samples": args.samples,
                "results": results,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
