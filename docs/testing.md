# Run Python tests

`peaches test` discovers and runs trusted Python tests. The default backend
runs standard-library unittest suites. Use `--backend native` for test functions.
It defaults to the `tests` directory and the filename glob `test*.py`.

```sh
peaches test tests/
peaches test tests/ --list --pattern 'test_*.py'
peaches test tests/ --select '*.UnitTests.test_fast' --json
peaches test tests/ --timeout 90 --events
```

Repeat `--select` to run any test whose fully qualified ID matches one of
the case-sensitive shell globs or exactly matches a supplied ID. Use
`--top-level-directory` to set the
unittest import root for package-relative imports. For example, use
`peaches test tests -t .` for a regular `tests` package. The worker imports
test modules and invokes unittest discovery hooks during `--list`. Test
methods and their fixtures run in execution mode.

The worker uses the same Python environment and working directory as the
runner, with a fresh interpreter and closed stdin. The unittest backend
runs one suite so module and class fixtures execute in discovery order,
including when selecting individual cases. Tests execute with your account's
permissions. The default 60-second timeout covers discovery and execution.
On timeout or interruption, Peaches stops the worker and its process group
on POSIX.
Tests that launch their own processes should manage their lifetime.

## Native function tests

```python
from peaches.testing import fixture, parametrize, raises


@fixture
def records(tmp_path):
    path = tmp_path / "records.txt"
    path.write_text("ready", encoding="utf-8")
    return path


@parametrize("count", [1, 2])
def test_records(records, count):
    assert records.read_text(encoding="utf-8") == "ready"
    assert count > 0
    with raises(ValueError, match="invalid"):
        int("invalid")
```

```sh
peaches test tests --backend native --list
peaches test tests --backend native --json
```

The native backend collects synchronous, module-level functions named
`test_*`. Parametrization expands a function into separately selectable
IDs. Provide `ids=` for explicit labels. Automatic IDs use the parameter
name and case index for strings longer than 100 characters. `raises`
accepts exception types and an optional regular expression.
The object entered by `with raises(...) as caught` exposes the caught
exception as `caught.value` after the block.

Required arguments resolve to parameters or named fixture providers.
Providers are visible in their test module or from a `conftest.py`
between the import root and the test module's directory. The test module
and then the nearest directory take precedence. Each case gets its own
fixture values. The runner validates the selected dependency graphs before
execution and finalizes yield fixtures in reverse acquisition order.

| Fixture | Behavior |
| --- | --- |
| `tmp_path` | A temporary directory as a `Path`, removed after the case. |
| `monkeypatch` | `setattr`, `setenv`, and `chdir` restore changes after the case. Use `context()` to restore a group of changes earlier, including when the block raises. |
| `capsys` | Captures Python text streams. |
| `capfd` | Captures stdout and stderr descriptors, including inherited subprocess output. |

The capture fixtures return `(out, err)` from `readouterr()` and drain
the captured output. Remaining text joins the worker output when the
fixture is finalized.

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
Pass `backend="native"` to collect native function tests.
`on_event` is optional and receives each `TestEvent` in order while the
worker runs. `report.events` retains the received events. `report.to_dict()`
produces the schema-1 report.

## JSON reports and event stream

`--json` writes one report with the selected `test_ids`, completed test
`counts`, `blocked_test_ids`, elapsed `duration_seconds`, worker output, and run status.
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
| `test_blocked` | A discovered test could not start due to a setup error or skip. The detail gives the associated fixture ID. |
| `subtest_finished`, `fixture_finished` | An individual subtest outcome or a skip or error from module or class fixtures. |
| `run_error` | Discovery or execution could not complete. |
| `run_finished` | The worker completed its protocol. |
| `report` | The parent summarizes the run using the report fields. Previous event lines carry the event history. |

Counts cover completed test methods. Fixture and subtest events carry their
own outcomes. During execution, each selected ID must finish or be accounted
for by a fixture event. Omitted cases, duplicate identities, and malformed
worker records fail the run. The outcome values are `passed`, `failure`, `error`,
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
the worker and returns 130. The report marks the interruption and lists
discovered identities that had neither a terminal outcome nor a fixture block.

## Line coverage

```sh
peaches test tests --coverage-source src --coverage-exclude 'generated/*' --coverage-minimum 85
peaches test tests --coverage-source src --coverage-exclude-line 'if settings.debug:'
peaches test tests --coverage-source src --coverage-threads
peaches test tests --coverage-source src --json
```

The worker attributes Python line events to executable lines in the
selected source directory, including unimported files. Continuation lines
are attributed to their logical statement start. A parenthesized ellipsis
uses its expression's statement span. The `if TYPE_CHECKING:` and
`if typing.TYPE_CHECKING:` suites are excluded by default. Docstrings, ellipsis-only
function stubs, and CPython 3.14's generated annotation functions are
excluded. A `# pragma: no cover` comment or a match from the repeatable
`--coverage-exclude-line` option excludes its logical statement. On a
compound header it also excludes the associated indented suite. A pragma
on a decorator excludes its definition. Configured regular expressions
match one physical source line at a time.

The JSON coverage record includes relative paths, source SHA256 digests
and executable, executed, missing, and explicitly excluded lines. The
percentage threshold uses the unrounded ratio of the remaining executable
lines. Runs that fail or are interrupted cannot pass verification.

Use `peaches.coverage.LineCollector` as a context manager for line collection
outside the runner. `LineCoverage.merge` combines matching inventories and
rejects changes in file content, executable lines, exclusions, or thread
scope. The default scope is the worker's main thread. Use
`--coverage-threads` to also trace Python threads started through
`threading.Thread` during collection and joined before it ends. A worker
that leaves a thread running produces an incomplete run. JSON reports
include `coverage_status` when measurement was requested, including on
interruption or failure. A complete record covers line events in the
test worker for the selected thread scope. Child processes are outside
that scope, and their executed lines are absent from the result.

For an explicitly selected Python script, use
`peaches.coverage.collect_script_coverage(script, source, arguments)`.
It runs the script with the current interpreter in isolated mode, forwards
the arguments, and returns line facts after a successful exit and a complete
coverage report. The source inventory must match the parent's snapshot.
Combine compatible facts with `LineCoverage.merge`. This function covers
the selected interpreter and supports the collector's exclusions and joined
threads. Descendants of that interpreter are outside its scope.

The accepted measurement options are `--coverage-kind line` and
`--coverage-process-scope worker-only`. Branch and process-tree requests
exit 2. Use coverage.py or pytest-cov for branch measurement and automatic
process-tree attribution. Use the explicit script collector for selected
child interpreters. The collector rejects detected trace replacement,
added, removed, or modified sources in the selected inventory, incomplete
worker output, and unfinished threads.

`scripts/qualify_line_coverage.py --branch-corpus` records the reference
source arcs for partial and complete loop and exception paths. The same
paths qualify Peaches line attribution through `continue`, `break`, loop
`else`, and `finally`. The fixture checks that `# pragma: no branch` can
remove a missing branch while retaining the corresponding missing line.


### Worker and child-process qualification

Run `scripts/qualify_coverage_workers.py --evok-release 0.19.0` with
coverage.py 7.17.2 and the released Evok installed. The harness drives the
same workload through both Peaches workers, checks repeated worker line
reports and explicit child collection against coverage.py, and confirms an
interrupted run has no complete coverage record. It also captures the
reference branch transitions before and after the child process. The Evok
fixture uses the installed release's distribution-name normalization
function, including its invalid-name branch.

The reference branch records establish a baseline for future branch
collection. The Peaches worker report continues to measure line coverage.
