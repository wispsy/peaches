# Lint compatibility and editor qualification

## Async rule evidence

From a checkout with the candidate Peaches wheel and Ruff 0.17.6 installed, run
both checks for the pinned Evok policy.

```sh
python scripts/qualify_ruff_core.py --async-evidence
python scripts/qualify_evok_ruff.py --inventory docs/evok-ruff-profile.json
```

The first report requires a shared positive fixture for every async code and
records the locations, exits, and target version for each fixture. Its 14 cases
include explicitly different results for stored coroutines, deferred generator
bodies, float zero delays, Python 3.10 `asyncio` timeouts, unresolved
`os.spawnv` modes, and waits that explicitly use `os.WNOHANG`. The inventory lists the ten active codes under
`active_bounded_async_rules`. These codes are opt-in and unavailable through
either versioned Core profile.

The installed candidate also matched Ruff across 55 shared rules in the 70
Python files of Evok `5527e88` and the 96 Python files of `e3f3c36`. Both scans
were clean. The injected fixtures supply the evidence that the shared async
diagnostics detect defects.

## Matched semantic and lint performance

`scripts/compare_performance.py` compared wheel-installed Peaches 0.5.1
from `075dab7` and `0d0c10b` with parse-py3 0.1.0 on Python 3.14.7,
macOS 27.2.1 ARM64. The fixed workload was Evok `eb93286` `src` with 27
Python files and `evok/cli.py` for the single-file case. Each revision ran
in a fresh process with warm filesystem caches. The script discarded one
warm-up pair, alternated order, and recorded seven samples per revision.
CLI timings include process startup and report serialization. The parse
and bindings timings isolate those stages inside the child process.

| Workload | Baseline median (range), ms | Candidate median (range), ms |
| --- | --- | --- |
| CLI startup | 57.24 (56.75–59.21) | 59.64 (58.89–64.48) |
| Full default lint | 234.73 (234.09–237.53) | 238.87 (236.54–242.37) |
| Single-file lint | 80.79 (80.58–83.94) | 83.20 (82.56–84.20) |
| Advice | 225.97 (224.91–234.51) | 228.59 (227.19–229.91) |
| Parse and compile | 157.63 (156.26–159.37) | 156.78 (156.25–158.13) |
| Binding facts | 40.74 (40.48–40.81) | 44.42 (44.13–45.18) |

Each build indexed 5,517 name reads. A separate `/usr/bin/time -l` full-lint
sample reported peak RSS of 33.0 MiB and 35.4 MiB respectively. The added
usage facts increased the binding phase by about 9% on this input. General
memory and runtime conclusions require more workloads and platforms.

On the same platform and interpreter, a separate runner measurement
compared Peaches `075dab7` and `1dfafde` with the 78 Enforce Type `3422040`
unittest cases from a neutral working directory. Both Peaches wheels were
0.5.1 and used parse-py3 0.1.0. Seven fresh invocations per configuration
followed one discarded warm-up round, with alternating launch order and
warm filesystem caches. Median wall times (ranges) include discovery, test
execution, and JSON output. They were 171.51 ms (167.97–172.99) before and
174.14 ms (173.14–176.23) after. With `--coverage-source` set to the installed
Enforce Type package directory, the candidate took 756.94 ms (740.00–783.50).

On the same host and workload, a fresh seven-sample comparison paired
`075dab7` with `fbdd6fd` after the F811 and line-exclusion changes.
Full default lint was 236.10 / 239.01 ms, single-file lint was
82.01 / 83.63 ms, and binding analysis was 41.23 / 46.95 ms.
Both indexed the same 5,517 reads. These workloads did not enable new lint
rules. The matched 78-test Enforce Type run took 172.45 / 177.42 ms,
and 767.06 ms with line coverage (765.32–768.22 ms). The coverage
measurement includes tracing, source inventory, and report serialization.

## Develop with Evok

| Profile | Current workflow |
| --- | --- |
| Bootstrap | Install Peaches with a standard Python installer. Build Evok and Evok Build from their checked-in PEP 517 backend using a standard frontend. Each project can bootstrap independently. |
| Native development | Evok manages the locked environment, tool execution, builds, and verification. Peaches runs its required tests in reciprocal CI, and Evok uses the published Peaches Core v2 lint profile. Ruff remains a separate policy audit, with pytest and pytest-cov retained for independent test and coverage comparisons. |
| Independent reference | Use standard Python installers, uv, unittest, Ruff, pytest, pytest-cov, and coverage.py for the relevant compatibility and differential checks. The Peaches sdist declares Evok Build as its PEP 517 backend. |

Peaches is the root of an Evok workspace, so installation makes the source
checkout importable inside its managed environment. Its runtime dependencies
are declared in the project metadata. Run `ev install` to resolve, lock, and
install the checkout and its dependencies. Use `ev sync` to replay the lock,
`ev env inspect` to see the active environment, and `ev exec` to verify and run
a command inside it. After changing source or package metadata, use
`ev install` to refresh the editable fingerprint. Use `ev add <requirement>`
and `ev remove <name>` for dependency changes.

```sh
ev exec peaches lint src tests --json
ev exec peaches arch --source-root src --json
ev exec peaches advise src --json
ev exec peaches test tests --json
ev build
```

Use published Evok 0.19.0 as a separate development tool. The distribution
build uses the pinned Evok Build backend declared in `pyproject.toml`.
The reciprocal qualification records the exact inputs and builds wheels
through PEP 517. Use `uv sync --locked` and
`uv run peaches test tests` for the standard frontend development path.

The reciprocal CI job exercises lock replay, successful and deliberately
failing commands and builds, byte-for-byte build repeats, and clean wheel
installation. It compares Evok's individual test identities and outcomes
against pytest. The separate package jobs establish independent artifact
compatibility, including Windows. Retain Ruff and coverage qualification
until the differential gates in the implementation plan pass.

For a Wispsy library migration, name workspace and index sources in
`[tool.evok.sources]` and opt a virtual root out of packaging with
`[tool.evok.workspace] package = false`. Start with `ev install`, replay
with `ev sync`, and inspect with `ev env verify`. Use `ev exec` for checks
and tests. Use `ev build --backend declared` when exercising an external
backend, or `ev build --cache --receipt build-receipt.json` for verified
native build reuse. Independently install the wheel or sdist and run the
existing reference checks before changing a required gate. Restore the
previous development environment with its existing lock and frontend if a
project fails qualification.

### Evok line coverage comparison

On macOS ARM64 with Python 3.14.7, wheel-installed Peaches 0.5.1 and
pytest 9.2.0 with pytest-cov 7.1.0 and coverage.py 7.17.2 each ran 104
Evok `c906f89` cases. The source trees and environment settings matched.
Both measured 3,292 executed lines out of 3,778 and agreed on the
executed and missing sets for all 30 files. The reciprocal job compares
the same line sets on Linux with Python 3.14 and records the exact source
and artifact identities in its uploaded evidence. Branch and subprocess
coverage remain open.

The updated reciprocal workload uses Evok `5527e88`. In independent wheel
environments on macOS ARM64 and Python 3.14.7, pytest 9.2.0 and Peaches
matched all 109 Evok identities and outcomes plus five runner controls.
The controls exercised assertion, setup, teardown, and subprocess failures
and verified continued execution. pytest-cov 7.1.0 and coverage.py 7.17.2
matched the executed and missing sets for all 30 Evok files, with 3,455 of
3,956 lines executed. pytest's checkout `pythonpath` is disabled and both
environments verify their installed Evok and Evok Build import paths.
The macOS run used published Evok Build 0.1.0 and parse-py3 0.1.0. A
Linux rerun found that Evok Build 0.1.0 can produce different wheel hashes
for identical sources because the `RECORD` ZIP entry uses the current
time. The reciprocal matrix uses the fixed Evok Build 0.1.1 wheel built
from the pinned Evok revision. Peaches continues to use published parse-py3.
Published Peaches 0.5.0 lacks the native runner option, so Evok keeps
its required pytest path while qualifying candidate wheels.

The same Python and coverage.py versions were used on two independently
installed pilot wheels. Enforce Type `3422040` matched the executed and
missing sets for all eight files (487 of 501 lines, 78 tests). Apiconn
`da69048` matched all seven files (445 of 480 lines, 10 tests). Both tools
ran the same `unittest` suites. These pilots exposed and verified fixes
for deferred annotation bytecode and inline ellipsis stubs.

The installed-wheel comparison in `scripts/qualify_line_coverage.py` runs
the same fixture twice on each of the `unittest` and native workers. The
complete Peaches reports agree across all four runs. Coverage.py 7.17.2
matches the executed, missing, and excluded line sets. The fixture covers
multiline conditionals and definitions with and without decorators,
configured exclusions, a `pragma: no branch` line, and a line reached only by a
joined Python thread.
Function stubs whose entire body is an ellipsis appear in excluded-line
reports, including the definition and decorator ranges.
It also checks exclusions for unguarded catch-all cases in `match` statements.
The case header is excluded when every executable body line is excluded.
Guarded and refutable patterns and partially excluded bodies retain their
case-header line.

Run `python scripts/qualify_line_coverage.py --boundaries` with
coverage.py installed to compare process and branch scope. The reference
collects branch transitions, honors `pragma: no branch`, and records two
child-only lines by instrumenting the child explicitly. Two runs of
Peaches match the reference's worker line attribution, report the child
lines as missing, and reject requests for branch and process-tree
measurement. These remain open adoption gates in
[PEACH-50](https://github.com/wispsy/peaches/issues/81).

Explicit child collection checks that the driver script matches its original
bytes before and after the child runs. This includes drivers outside the
measured source directory, whose revisions are outside the coverage inventory.

## Ruff overlap

The opt-in correctness corpus in `scripts/qualify_ruff_core.py` matches
Evok’s pinned Ruff 0.17.6 on 18 cases by code, file, start position, and exit
status. It covers duplicate imports, repeated function and class definitions,
replacements involving assignments, reads before and after replacement,
overloads, exclusive branches, and inline suppressions. F811 remains
conservative when decoration, control flow, or unresolved references obscure
the binding. Evok retains its required `ruff check` gate.

`docs/evok-ruff-profile.json` records the actual Evok configuration at
`5527e88` under the locked Ruff 0.17.6. It includes 407 enabled rules,
72 discovered files, one source suppression, and zero baseline findings.
The configuration targets Python 3.12, respects ignore files, and uses no
per-file rule overrides. At Evok `c62e148`, Ruff 0.17.6 produced the same
407-rule inventory and checked 74 files with no findings. The check
selected the repository's configuration explicitly with
`ruff check --config pyproject.toml --show-settings src/evok/index.py`.
The versioned profile qualifies a bounded policy. Full mandatory-profile
replacement remains open in [PEACH-49](https://github.com/wispsy/peaches/issues/80).

The opt-in format rules cover F501–F509 and F521–F525. Run
`python scripts/qualify_ruff_core.py --formats` to compare mapping keys,
positional counts, conversion characters, nested replacement fields and
suppressions with Ruff 0.17.6. Peaches accepts punctuation in Python-valid
bracket keys, escaped braces in nested specifications, and non-consuming
percent formats supplied with a mapping. Mixed brace numbering reports
F525 as the primary defect. Positional field indices follow Python's
recognition of decimal digits, including Unicode digits.

Run `python scripts/qualify_evok_ruff.py --inventory docs/evok-ruff-profile.json`
to classify the recorded Evok policy against the installed Peaches rule catalog
without running Ruff. The inventory distinguishes direct and partial mappings,
missing active codes, out-of-policy implementations and reference inputs.
A direct mapping identifies an implemented diagnostic. The comparison reports
supply the separate evidence of matching behavior.

With Peaches installed, run `python scripts/qualify_evok_ruff.py /path/to/evok`
to compare the active root policy with Ruff 0.17.6. The JSON report records
the Evok revision and working-tree state, independent Python file selections,
the enabled rule inventory, and shared findings by file, code, and position.
Ruff's TOML inputs and diagnostics appear separately in the report. Run
`python scripts/qualify_evok_ruff.py --controls` to exercise shared findings,
inline suppression, Git ignores, and a malformed project TOML file diagnosed
by both tools. The project control matches file, code, line and failing exit.
TOML parser messages and intra-line positions can differ. The inventory
marks RUF200 as partial for broader Ruff compatibility. Run
`python scripts/qualify_evok_ruff.py --metadata` to check shared schema
defects and specification-backed differences, including static and dynamic
scalar conflicts, dependency group references, and SPDX expressions.

Run `python scripts/qualify_ruff_core.py --imports` for the future import and
wildcard scope fixtures. Peaches retains its required Python syntax finding
on compiler-rejected inputs, including when the lint finding is suppressed.

Run `python scripts/qualify_ruff_core.py --statement-boundaries` for
starred targets, built-in print redirection, loop and function transfers,
and bare except ordering. The F621 test also uses CPython's compiler as
the reference. A target with 256 expressions before the star is rejected
by CPython and accepted by Ruff 0.17.6. F633 uses lexical bindings and
unconditional builtins imports, and skips class-body or potentially
shadowed names when the binding index cannot establish their identity.

Run `python scripts/qualify_ruff_core.py --statements` to compare the
opt-in E402, E701, E702, E703, E722, E731, F541, F631, F632, F634, F842, and F901 rules with the
same Ruff version. The fixtures cover module import placement, inline compound
suites, statement separators, lambda assignments, f-strings, tuple tests, literal identity
comparisons, unused local annotations, raises of `NotImplemented`, and
rule-specific suppressions. Select them
with `[tool.peaches.lint]` and `select = ["E402", "E701", "E702", "E731"]`.
The E402 comparison includes module docstrings, dunder assignments,
and direct imports or aliases used to change `sys.path` and `os.environ`.

The comparison uses Ruff 0.17.4 with `W291` and `W293` explicitly enabled.
The overlap covers trailing ASCII spaces and tabs on nonblank lines outside
string literals. Both tools locate the same text and offer a safe removal
on the ordinary and Unicode cases. To map locations, convert Ruff's
one-based character columns to Peaches' zero-based UTF-8 byte columns.

| Case | Peaches | Ruff |
| --- | --- | --- |
| Spaces after an ASCII assignment | `PCH001`, bytes 5–7 | `W291`, columns 6–8 |
| Tab after an assignment containing `é` | `PCH001`, bytes 6–7 | `W291`, columns 6–7 |
| Blank line containing a tab | No finding | `W293`, safe fix |
| Whitespace inside a multiline string | No finding | Two `W291` findings, unsafe fixes |
| Trailing whitespace with `# noqa: W291` | `PCH001`, safe fix | Suppressed |
| Function-local `global` declaration | `PCH101` | Outside the selected Ruff codes |

Endpoints are half-open. The evidence covers these fixtures and establishes
no broader Ruff rule or suppression compatibility.

## Startup and changed-file cost

Nine fresh CLI processes per workload on macOS 27.2.1 arm64 and CPython
3.14.7. Durations include process startup, source reads, analysis, and JSON
serialization. The filesystem cache was left in its normal state. The
changed-file measurement passes only that file to lint. It uses no
persistent cache and makes no incremental project-graph claim.

| Repository and scope | Files | Full lint, median (range) | Changed-file lint, median (range) | Full architecture, median (range) |
| --- | ---: | ---: | ---: | ---: |
| Pretty Notebook library at `5dc06a3` | 64 | 464.5 ms (444.5–587.3) | 74.3 ms (73.2–80.4) | 674.3 ms (659.6–739.2) |
| serve-asgi library at `dc7bcda` | 15 | 126.4 ms (122.9–128.7) | 70.0 ms (68.5–72.6) | 155.1 ms (152.3–159.5) |

Reproduce with the sibling repositories at those revisions and the Ruff
binary above installed on `PATH`.

```sh
uv run python scripts/qualify_adoption.py \
  --project "Pretty Notebook" ../prettynb/src prettynb/cli.py \
  --project serve-asgi ../serve-asgi/src serve_asgi/http.py
```

## Next adapter

Implement an on-save editor task for one Python file using
`peaches lint FILE --json-schema 2`. Map UTF-8 byte columns to the editor's
coordinate system and replace that file's findings on each save. Treat
exit 1 as a report with findings and exit 2 as an invocation failure.
The observed single-file runs support this starting point. Keep full
architecture analysis in a project-level command so the editor doesn't
rebuild the graph on every save.

## Verification foundation alpha

Compare the pre-release foundation at `4f78943` with the `0.2.0a2` rule
policy on the same Pretty Notebook and serve-asgi revisions above. Each
workload used nine fresh processes per revision on macOS arm64 and CPython
3.14.7, alternating revision order. Without a configured lint policy, every
pair produced byte-identical JSON and the same exit status.

| Repository | Workload | Files | Before, median (range) | 0.2.0a2, median (range) |
| --- | --- | ---: | ---: | ---: |
| Pretty Notebook | Full lint | 64 | 465.0 ms (437.2–498.9) | 457.2 ms (439.5–550.0) |
| Pretty Notebook | Single-file lint | 1 | 80.5 ms (74.0–93.3) | 78.2 ms (73.5–93.3) |
| Pretty Notebook | Full architecture | 64 | 716.2 ms (673.3–1037.0) | 758.0 ms (670.2–1105.4) |
| serve-asgi | Full lint | 15 | 136.9 ms (126.9–146.7) | 131.6 ms (126.9–168.0) |
| serve-asgi | Single-file lint | 1 | 87.4 ms (74.7–242.2) | 80.0 ms (76.3–105.6) |
| serve-asgi | Full architecture | 15 | 165.0 ms (160.6–176.1) | 166.2 ms (161.3–183.9) |

Run the adoption command above with each revision's `src` on `PYTHONPATH`
and the same interpreter and parser installation to repeat the workloads.
The ranges overlap. The observations establish a baseline for later
optimization and make no throughput or regression claim.

## Edit validation alpha

Compare `0.2.0a2` at `e012964` and `0.2.0a3` on 40 synthetic UTF-8
files, ten under `src/generated/`. Each file contains a trailing-space
assignment `café = 1` with an inline `PCH101` suppression, followed by
`def changed():` and its indented `global value` declaration. All three
lines end with two spaces and a newline. The configuration scans `src`,
sets `PCH101` to warning, and ignores `PCH001` under `src/generated/*`.
From the fixture root, run `peaches lint --json` and `peaches fix`
against each revision with the same interpreter and parser installation.

| Workload | 0.2.0a2, median (range) | 0.2.0a3, median (range) |
| --- | ---: | ---: |
| Configured lint | 67.4 ms (65.3–90.1) | 66.6 ms (64.7–69.6) |
| Configured fix preview | 74.4 ms (72.9–76.6) | 76.1 ms (74.8–77.9) |

Both commands produced identical output and exit statuses across nine
alternating pairs of fresh processes on macOS arm64 and CPython 3.14.7.
The fixture exercises severity overrides, suppressions, and fix validation on
a small project. The timings describe this workload on that interpreter.

## Shared analysis session

Compare `0.2.0a3` at `be701b3` with `0.3.0a1` on a generated project
with 62 files, including guarded imports and nested comprehensions.
The configured runs use a lint severity override and an architecture
boundary. Report contents matched for every workload.

| Workload | 0.2.0a3 time, median (range) | 0.3.0a1 time, median (range) | Peak Python allocations, before → after |
| --- | ---: | ---: | ---: |
| Cold `peaches --help` | 57.5 ms (55.5–71.6) | 57.5 ms (54.2–59.3) | |
| Default lint | 75.1 ms (74.0–76.7) | 74.2 ms (72.8–80.3) | 1,045,284 → 1,045,172 B |
| Configured lint | 75.8 ms (74.7–77.6) | 74.3 ms (73.3–75.5) | 1,046,861 → 1,047,152 B |
| Default architecture | 109.2 ms (107.7–113.3) | 75.8 ms (75.2–77.1) | 10,465,760 → 564,320 B |
| Configured architecture | 110.0 ms (106.7–206.5) | 74.2 ms (73.1–77.5) | 10,468,874 → 565,729 B |

Timings use five alternating pairs of fresh processes on macOS arm64
and CPython 3.14.7. Analysis timing starts after importing Peaches and
ends when the report returns. The memory column uses a separate
`tracemalloc` sample per revision and workload. It covers Python allocations
during analysis. On this fixture, peak traced allocations for architecture
fell by about 95%.

### Case study: retain import facts instead of source contexts

The original graph builder kept a source context for each module while it
resolved imports. Each context carried its source and syntax tree. The
shared session yields one context at a time, and graph construction keeps
module identities, import sites, and guard coordinates for the resolution
pass. This lets the larger per-source data become collectible as that pass
advances to the next file.

On the 62-file default architecture workload above, peak traced Python
allocations fell from 9.98 MiB to 0.54 MiB (94.6%). Median analysis time fell
from 109.2 ms to 75.8 ms (30.6%). Matching reports checked that the
change preserved graph and policy output. The memory result represents
`tracemalloc` measurements and the timings exclude process startup.
The lint workloads, which already processed contexts per file, stayed near
their baseline.

```sh
baseline=$(mktemp -d)
git archive v0.2.0a3 src | tar -x -C "$baseline"
uv run python scripts/qualify_session.py --baseline-src "$baseline/src"
```

## Reasoning and advice in 0.4.0

The workload uses the 64 Pretty Notebook files from `5dc06a3` and one
additional `loop.py` containing `for i in [n for n in items]: pass`.
From the fixture root, run `peaches lint --json src loop.py` against
`0.3.0a1` at `d4dd897` and `0.4.0` with the same interpreter and parser
installation. Run `peaches advise --json src loop.py` against `0.4.0`.

| Workload | Median (range) | Exit status |
| --- | ---: | ---: |
| 0.3.0a1 lint | 448.9 ms (444.5–477.1) | 1 |
| 0.4.0 lint | 451.3 ms (443.6–459.1) | 1 |
| 0.4.0 advice | 587.3 ms (581.2–593.1) | 0 |

Seven fresh processes per workload on macOS arm64 and CPython 3.14.7
include startup, source discovery, analysis, and JSON serialization.
Runs alternated the order of the three workloads. Lint output was
byte-identical across revisions. Advice consistently reported two
assessments, including the fixture loop. These timings characterize the
cost of the analyses on this workload. They do not measure the runtime
effect of changing a comprehension into a generator expression.

Both 0.4.0 artifacts passed strict metadata checks and all 37 tests in
clean macOS installations on Python 3.14.7. The package qualification
also exercises the installed `peaches advise` entry point. GitHub Actions
qualifies both artifacts on the supported Linux, macOS, and Windows matrix.

## Reasoning qualification in 0.4.1

The reviewed `0.4.0` commit `4df5828` builds a set of assumption IDs before
validating references. Both newly built artifacts from that revision passed
all 37 tests and reported PCH201 from the installed CLI on macOS arm64 and
Python 3.14.7. The `0.4.1` tests cover dangling alternative preconditions and
recommendations that omit a required condition. Packaging qualification
compares the installed console script's advice report with the schema-1
fixture. `symtable` fixtures qualify supported binding ownership on Python
3.12 and 3.14, and advisory tests check AST isolation for external evaluators.

## Test execution in 0.5.0

For each distribution, qualification runs the worker and runner contract
tests using standard-library unittest in a clean Python environment. It
then uses the installed `peaches test` console script to run the full
Peaches suite and checks that the selection is nonempty and each selected
test produces an outcome. The Linux, macOS, and Windows package matrix
exercises discovery and filtering, module and class fixtures, subtests,
JSON and live events, output isolation, timeout, and premature worker exit.

## Evok qualification for native tests

Use Evok at [`763bcc7`](https://github.com/wispsy/evok/tree/763bcc7473d1169e6a02705eeacd21a17f32c451)
as the function-based test baseline. On macOS arm64, CPython 3.12.16 and
3.14.7 both matched pytest 9.2.0 on all 74 Evok cases, including
parameter IDs. The comparison also matched a deliberately failing case
and verified that both runners finalized its yield fixture. The native
environment contained Evok, Evok Build, and Peaches and their first-party
requirements.

The qualification script makes temporary copies of the snapshot. It
converts the audited pytest imports, fixture decorators, parametrization,
and exception assertions in the native copy. It verifies collection and
results separately. Supply interpreters with the reference and native
packages installed.

```sh
python scripts/qualify_evok.py "$evok_snapshot" \
  --pytest-python "$reference_python" --native-python "$native_python"
```

When a test uses a pytest feature outside the converter's scope, pass its
`--exclude-case tests/path.py::test_name` explicitly. The script removes
and reports the named case in both disposable copies. Run the full
reference suite separately to exercise the excluded cases.

The advisory pilot checked 52 Python files in `src`, `tests`, and
`packages` with the Python 3.12 target. Lint selected `PCH001` and
`PCH101` and reported two `PCH101` warnings in `src/evok/importer.py`.
Advice produced no assessments, architecture passed for both package
roots, and Ruff 0.17.4 reported zero findings. Evok's own workspace
graph resolved the Evok Build dependency, and its workspace build
produced a wheel and sdist for each distribution.


## Documentation build

From the repository root, build the same HTML used by the Read the Docs
configuration:

```sh
uv run --no-project --with-requirements docs/requirements.txt \
  sphinx-build -W --keep-going -b html docs /tmp/peaches-docs
```

## Qualification for collection advice

Run the affected tests locally before submitting a task. For example,
`python scripts/qualify_impact.py task src/peaches/advice.py` runs advice,
reporting and verification tests alongside the syntax and assessment
invariants. Pass each changed path for working-tree checks.

The private batch checks the integrated tree on Ubuntu, macOS and Windows
using `scripts/qualify_impact.py batch --base <reviewed-base>`. The
receipt records the paths, selected groups, discovered IDs, actual
results and worker elapsed time. An empty diff, an unmapped path or a
change to shared analysis, bindings, execution or coverage runs the full
suite. The map starts with advice and its direct dependents.

At checkpoints, build the wheel and sdist and run `scripts/qualify.py`
against both installed artifacts. Use the receipt durations to compare
selection with full runs on each platform. Coverage history may inform
future mappings. Qualification relies on explicit dependencies and a
full-suite fallback.

### Collection preview controls

Run `python scripts/qualify_collection_previews.py --output evidence.json`
with Peaches installed. The script validates and applies Peaches proposals
only to its temporary fixtures, then executes the original and revised
functions with CPython. It compares the result, order of producer and
consumer calls, short-circuiting, late exceptions and generator handling
of `StopIteration`.

The same command records median elapsed time across five samples and
traced peak memory in a separate execution for 50,000 items by default.
Use `--size` and `--samples` to vary the workload. Timing and memory are
observations for that interpreter and workload. The controls assert
behavior and leave performance measurements unthresholded.
