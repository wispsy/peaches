# Run Python tests

`peaches test` discovers and runs trusted standard-library unittest suites.
It defaults to the `tests` directory and the filename glob `test*.py`.

```sh
peaches test tests/
peaches test tests/ --list --pattern 'test_*.py'
peaches test tests/ --select '*.UnitTests.test_fast' --json
peaches test tests/ --timeout 90 --events
```

Repeat `--select` to run any test whose fully qualified ID matches one of
the case-sensitive shell globs. Use `--top-level-directory` to set the
unittest import root for package-relative imports. For example, use
`peaches test tests -t .` for a regular `tests` package. The worker imports
test modules and invokes unittest discovery hooks during `--list`. Test
methods and their fixtures run in execution mode.

The worker uses the same Python environment and working directory as the
runner, with a fresh interpreter and closed stdin. It runs one suite so
unittest manages module and class setup and teardown in discovery order,
including when selecting individual cases. Tests execute with your account's
permissions. The 60-second default timeout covers discovery and execution. On timeout or
interruption, Peaches stops the worker and, on POSIX, its process group.
Tests that launch their own processes should manage their lifetime.

## Python API

```python
from peaches.testing import run_tests

report = run_tests(
    "tests",
    select=("*.UnitTests.*", "*.test_cli"),
    timeout=90,
    on_event=lambda event: print(event.kind, event.test_id),
)
print(report.passed, report.counts)
```

Pass `list_only=True` to return selected IDs in `report.test_ids`.
`on_event` is optional and receives each `TestEvent` in order while the
worker runs. `report.events` retains the received events. `report.to_dict()`
produces the schema-1 report.

## JSON reports and event stream

`--json` writes one report with the selected `test_ids`, completed test
`counts`, elapsed `duration_seconds`, worker output, and run status.
`stdout` and `stderr` contain up to 1 MiB each, with companion
`stdout_truncated` and `stderr_truncated` flags. `problem` explains an
incomplete run and `timed_out` identifies a timeout.

`--events` writes one JSON record per line. Each event has `schema` (1),
`kind`, and nullable `test_id`, `outcome`, `detail`, and
`duration_seconds` fields. Events are ordered as the worker observes them.

| Kind | Meaning |
| --- | --- |
| `run_started` | The worker started discovery. |
| `discovered` | A selected test ID, in discovery order. |
| `test_started`, `test_finished` | A test method started or completed. |
| `subtest_finished`, `fixture_finished` | An individual subtest outcome or a skip or error from module or class fixtures. |
| `run_error` | Discovery or execution could not complete. |
| `run_finished` | The worker completed its protocol. |
| `report` | The parent summarizes the run using the report fields. Previous event lines carry the event history. |

Counts cover completed test methods. Fixture and subtest events carry their
own outcomes. The outcome values are `passed`, `failure`, `error`,
`skipped`, `expected_failure`, and `unexpected_success`. An interrupted
worker can leave partial events before the final report.

| Exit status | Meaning |
| --- | --- |
| 0 | Discovery or execution completed successfully. |
| 1 | A test, subtest, or fixture failed, or an expected failure passed unexpectedly. |
| 2 | Invalid input, discovery error, empty selection, timeout, or worker failure. |
| 130 | The caller interrupted the run. |

Argument errors go to standard error. Once started, failed and incomplete
runs still produce a JSON report when requested. On Ctrl+C, the CLI stops
the worker and returns 130.
