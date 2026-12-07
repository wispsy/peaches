"""Measure two installed Peaches revisions on the same immutable source workload."""

import argparse
import json
import platform
import statistics
import subprocess
from pathlib import Path
from time import perf_counter

_SEMANTICS = """
from pathlib import Path
from time import perf_counter
from peaches.analysis import analyse_source
import json, sys
root = Path(sys.argv[1])
inputs = [(path, path.read_bytes()) for path in sorted(root.rglob("*.py"))]
start = perf_counter()
contexts = [analyse_source(path, source, None) for path, source in inputs]
parsed = perf_counter()
references = sum(len(context.bindings.references) for context in contexts)
print(json.dumps({"parse_compile_ms": 1000 * (parsed - start),
                  "bindings_ms": 1000 * (perf_counter() - parsed),
                  "files": len(inputs), "references": references}))
"""


def _run(python, arguments, cwd):
    start = perf_counter()
    result = subprocess.run(
        [str(python), "-I", *arguments],
        cwd=cwd,
        capture_output=True,
        check=False,
        timeout=60,
    )
    elapsed = 1000 * (perf_counter() - start)
    if result.returncode not in (0, 1):
        raise RuntimeError(result.stderr.decode("utf-8", "replace"))
    return elapsed, result.stdout


def _summarize(samples):
    return {
        "median": round(statistics.median(samples), 2),
        "minimum": round(min(samples), 2),
        "maximum": round(max(samples), 2),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("changed_file", type=Path)
    parser.add_argument("--input-revision", required=True)
    parser.add_argument("--baseline-revision", required=True)
    parser.add_argument("--candidate-revision", required=True)
    parser.add_argument("--samples", type=int, default=7)
    options = parser.parse_args()
    if options.samples < 2:
        parser.error("At least two paired samples are required")
    source = options.source.resolve(strict=True)
    changed = source / options.changed_file
    interpreters = {
        "baseline": options.baseline.absolute(),
        "candidate": options.candidate.absolute(),
    }
    workloads = {
        "startup_ms": ("-m", "peaches", "--help"),
        "full_default_lint_ms": ("-m", "peaches", "lint", str(source), "--json"),
        "single_file_lint_ms": ("-m", "peaches", "lint", str(changed), "--json"),
        "advice_ms": ("-m", "peaches", "advise", str(source), "--json"),
    }
    samples = {
        label: {
            metric: [] for metric in (*workloads, "parse_compile_ms", "bindings_ms")
        }
        for label in interpreters
    }
    config = {}
    for iteration in range(options.samples + 1):
        order = (
            tuple(interpreters) if iteration % 2 == 0 else tuple(reversed(interpreters))
        )
        for label in order:
            python = interpreters[label]
            for metric, command in workloads.items():
                elapsed, _ = _run(python, command, source.parent)
                if iteration:
                    samples[label][metric].append(elapsed)
            _, output = _run(python, ("-c", _SEMANTICS, str(source)), source.parent)
            details = json.loads(output)
            if iteration:
                for metric in ("parse_compile_ms", "bindings_ms"):
                    samples[label][metric].append(details[metric])
            config[label] = {key: details[key] for key in ("files", "references")}
    for label, python in interpreters.items():
        _, version = _run(
            python,
            (
                "-c",
                (
                    "import platform; from importlib.metadata import version; "
                    "print(platform.python_version(), version('peaches'), version('parse-py3'))"
                ),
            ),
            source.parent,
        )
        config[label]["python_peaches_parser"] = version.decode().strip()
    print(
        json.dumps(
            {
                "platform": platform.platform(),
                "input_revision": options.input_revision,
                "changed_file": options.changed_file.as_posix(),
                "baseline_revision": options.baseline_revision,
                "candidate_revision": options.candidate_revision,
                "samples_per_revision": options.samples,
                "method": "Alternating process order after a discarded warm-up pair",
                "environment": config,
                "timings": {
                    label: {
                        metric: _summarize(values)
                        for metric, values in measured.items()
                    }
                    for label, measured in samples.items()
                },
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
