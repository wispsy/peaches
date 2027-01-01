"""Compare generated collection previews using trusted CPython fixtures."""

import argparse
import json
import platform
import statistics
import tempfile
import time
import tracemalloc
from pathlib import Path

from peaches import advise, plan_edits

REDUCE = """\
def run(values, produce):
    return sum([produce(item) for item in values])
"""
LOOP = """\
def run(values, produce, consume):
    for value in [produce(item) for item in values]:
        consume(value)
"""
SHORT_CIRCUIT = REDUCE.replace("sum(", "any(")


def variants(root, name, source, code):
    path = root / f"{name}.py"
    path.write_text(source, encoding="utf-8")
    report = advise(path, preview=True)
    preview, = report.previews
    assessment, = report.files[0].assessments
    if not report.passed or preview.code != code or preview.alternative != "generator":
        raise AssertionError(report.to_dict())
    proposal = next(item for item in assessment.alternatives if item.id == preview.alternative)
    plan = plan_edits(path, proposal.edits, allow_unsafe=True)
    if plan.diff != preview.diff:
        raise AssertionError("The generated proposal differs from the validated diff")
    plan.apply()
    revised = path.read_text(encoding="utf-8")
    functions = []
    for variant, text in (("eager", source), ("preview", revised)):
        namespace = {}
        exec(compile(text, f"{name}-{variant}.py", "exec"), namespace)
        functions.append(namespace["run"])
    return functions


def observe(function, *, loop=False, failure=None):
    events = []

    def produce(value):
        events.append(f"produce {value}")
        if value == 2 and failure is not None:
            raise failure("producer")
        return value

    def consume(value):
        events.append(f"consume {value}")

    args = ((1, 2), produce, consume) if loop else ((1, 2), produce)
    try:
        result = {"result": function(*args)}
    except (ValueError, StopIteration, RuntimeError) as error:
        result = {"exception": type(error).__name__, "message": str(error)}
    return {**result, "events": events}


def compare(loop, reducer, short_circuit):
    both_produced = ["produce 1", "produce 2"]
    blocked = {"exception": "ValueError", "message": "producer", "events": both_produced}
    cases = {
        "reduce": (reducer, {}, [{"result": 3, "events": both_produced}] * 2),
        "loop_order": (loop, {"loop": True}, [
            {"result": None, "events": [*both_produced, "consume 1", "consume 2"]},
            {"result": None, "events": ["produce 1", "consume 1", "produce 2", "consume 2"]},
        ]),
        "late_error": (loop, {"loop": True, "failure": ValueError}, [
            blocked,
            {**blocked, "events": ["produce 1", "consume 1", "produce 2"]},
        ]),
        "short_circuit": (short_circuit, {"failure": ValueError}, [
            blocked,
            {"result": True, "events": ["produce 1"]},
        ]),
        "stop_iteration": (reducer, {"failure": StopIteration}, [
            {"exception": "StopIteration", "message": "producer", "events": both_produced},
            {"exception": "RuntimeError", "message": "generator raised StopIteration", "events": both_produced},
        ]),
    }
    observed = {}
    for name, (functions, options, expected) in cases.items():
        records = [observe(function, **options) for function in functions]
        if records != expected:
            raise AssertionError(f"{name}: {records!r} != {expected!r}")
        observed[name] = dict(zip(("eager", "preview"), records, strict=True))
    return observed


def measure(function, expected, samples):
    if function() != expected:
        raise AssertionError("The benchmark returned an unexpected result")
    timings = []
    for _ in range(samples):
        start = time.perf_counter_ns()
        result = function()
        timings.append(time.perf_counter_ns() - start)
        if result != expected:
            raise AssertionError("The benchmark result changed between samples")
    tracemalloc.start()
    try:
        result = function()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    if result != expected:
        raise AssertionError("The traced benchmark returned an unexpected result")
    return {"median_ns": statistics.median(timings), "peak_traced_bytes": peak}


def profile(loop, reducer, size, samples):
    values = range(size)

    def produce(value):
        return value * 3 + 1

    def consume(value):
        if value < 1:
            raise ValueError(value)

    measured = {}
    total = size + 3 * size * (size - 1) // 2
    for name, pairs, args, expected in (
        ("sum", reducer, (values, produce), total),
        ("for", loop, (values, produce, consume), None),
    ):
        measured[name] = {
            variant: measure(lambda: function(*args), expected, samples)
            for variant, function in zip(("eager", "preview"), pairs, strict=True)
        }
    return measured


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--size", type=int, default=50_000)
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.size < 1 or args.samples < 1:
        parser.error("size and samples must be positive")
    if platform.python_implementation() != "CPython":
        parser.error("the controls require CPython")

    with tempfile.TemporaryDirectory(prefix="peaches-collection-") as temporary:
        root = Path(temporary)
        loop = variants(root, "iteration", LOOP, "PCH201")
        reducer = variants(root, "sum", REDUCE, "PCH206")
        short_circuit = variants(root, "any", SHORT_CIRCUIT, "PCH206")
        report = {
            "schema": 1,
            "python": platform.python_version(),
            "system": platform.system(),
            "machine": platform.machine(),
            "controls": compare(loop, reducer, short_circuit),
            "benchmark": {
                "size": args.size, "samples": args.samples,
                "workloads": profile(loop, reducer, args.size, args.samples),
            },
        }
    contents = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(contents, encoding="utf-8")
    else:
        print(contents, end="")


if __name__ == "__main__":
    main()
