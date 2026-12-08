# Project verification

Run `peaches verify` to verify the current project's configured stages.
Use `--config path/to/pyproject.toml` to select a different configuration
file. With Evok, run `ev exec peaches verify` after installing the
project's development environment.

```toml
[tool.peaches]
source-roots = ["src", "tests"]
target-version = "3.14"

[tool.peaches.verify]
syntax = true
lint = "wispsy-core-v1"
architecture = true
tests = { directory = "tests", backend = "unittest", timeout = 120 }
coverage = { source = "src", minimum = 80 }
advice = false

[tool.peaches.architecture]
severity = "error"
deny = [{ from = "example.domain", to = "example.interface" }]
```

Syntax runs by default. Other stages are opt-in. Source roots, target
grammar and lint settings use the same configuration as the standalone
commands. For lint, select a versioned profile. Architecture follows the
configured dependency rules and severity. Advice remains advisory.

Set `tests = true` to use unittest discovery in `tests` with the
`test*.py` pattern and a 60-second timeout. A table can override
`directory`, `backend` (`unittest` or `native`), `pattern`, and
`timeout`. Enable this stage for trusted projects whose tests you intend
to execute. Test and coverage directories are relative to the config file
unless specified as absolute paths.

Coverage requires tests. `coverage = true` measures worker line coverage
under `src`. Set `source` in the table to select a different directory and
`minimum` to enforce a percentage. Retain independent checks when your
project requires branch or subprocess coverage. All selected tests run
regardless of the static findings.

## Results

`peaches verify --json` emits schema 1. The Python API
`peaches.verify(config=...)` returns the same result through
`VerificationReport.to_dict()`.

| Field | Meaning |
| --- | --- |
| `schema` | Verification report version. |
| `passed`, `exit_code` | Overall result and corresponding CLI exit code. |
| `duration_seconds` | Wall-clock time for the configured run. |
| `stages` | Enabled stages in execution-report order. Each includes `name`, `outcome`, `exit_code`, `duration_seconds`, and `evidence`. |

Stage outcomes are `passed`, `failed`, `advisory`, or `incomplete`.
Evidence reuses the existing [diagnostic](reports.md),
[advice](reasoning.md), and [test](testing.md) contracts. Coverage evidence
contains its measurement status, any completed measurement, and the
configured minimum when present. Its duration includes the test run that
collected it. The overall duration measures the workflow once.

The exit codes are 0 for success, 1 for blocking findings or unsuccessful
tests, 2 for invalid input or incomplete execution, and 130 for
interruption. An invalid configuration is reported on standard error.
