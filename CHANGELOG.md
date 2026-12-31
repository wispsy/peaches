# Changelog

## 0.20.0

- Use Evok 0.19.0 packaging primitives for project versions, requirements,
  markers, and distribution names. Project lint keeps parse-toml source
  locations and local SPDX validation.
- Add the selected async cancellation, discarded coroutine, blocking call,
  and literal sleep diagnostics. Expand opt-in Bugbear checks for literal
  attributes, callback captures, and exception tuples.
- Add boolean simplification, dynamic execution diagnostics, import block
  ordering, and selected version-aware typing and stub rules. These checks
  are available for explicit selection.
- Validate suppression anchors in explicit edits and reject stale plans
  when their input has been deleted. Qualify edit previews against exact
  bytes and independent compiler and tokenizer checks.
- Compare both coverage workers and explicit child collection with
  coverage.py. Refresh installation and development instructions and add
  a Sphinx documentation site configuration.

## 0.19.0

- Add the opt-in `wispsy-core-v2` lint profile with 23 selected rules and
  explicit Python, stub, and project TOML inputs.
- Use parse-toml for project lint on every supported Python version, with
  consistent source locations and parser limits.

## 0.18.0

- Follow direct function-local aliases of comprehension loop items in PCH201.
  Report possible retention through stores and call arguments, and identify
  direct returns and yields of produced items.

## 0.17.0

- Track assignment-expression bindings through short-circuit match guards,
  including assignments visible to later cases.
- Link PCH201 producer reads to direct item or attribute writes through the
  same binding and identify stores that may retain a produced value.

## 0.16.0

- Follow assignment expressions through short-circuit while conditions, loop
  back edges, and the separate exhaustion and break exits.
- Add opt-in F842 diagnostics for unused local annotations.

## 0.15.0

- Track assignment expressions through short-circuit `if` conditions and
  distinguish paths that assign a name from paths that skip the assignment.
- Add opt-in E703 diagnostics for unnecessary trailing semicolons.
- Compare repeated line-coverage reports between the unittest and native
  workers and against coverage.py, including exclusions and joined threads.

## 0.14.0

- Report bare exception handlers with opt-in E722 and honor Ruff suppressions.
- Compare the active Evok Ruff policy with installed Peaches, including selected
  Python files, shared findings, and Ruff-only TOML inputs.
- Distinguish calls in the first iterable, item production, and loop bodies in
  PCH201. Link call sites to conditional ordering and exception risks.

## 0.13.0

- Track function-local definitions through nested sequence, mapping, class,
  and OR patterns. Preserve capture sites across guards and loop transfers
  and account for possible captures left by failed destructuring.

## 0.12.0

- Track reaching definitions through literal and capture `match` cases,
  including guards and loop transfers.
- Add opt-in `F405` diagnostics for unresolved names that may come from a
  wildcard import. Honor line and file suppressions.
- Reject line-coverage reports when files enter or leave the selected
  source inventory during measurement.

## 0.11.0

- Opt in to Git ignore rules for source discovery and apply configured
  exclusions to explicit paths with `force-exclude`. Compare recursive,
  explicit, and forced file selection with Ruff.
- Track reaching definitions across ordered `except*` clauses, including
  earlier handlers that raise. Preserve loop transfers through cleanup.
- Verify the revision of explicit child coverage scripts, including
  scripts outside the measured source directory.

## 0.10.0

- Follow ordered entry and target assignment for sync and async context
  managers, including loop transfers and possible suppressed exceptions.
- Add opt-in E402 and E701 checks for import placement and inline compound
  suites. Honor standalone Ruff and Flake8 file suppressions for overlapping
  rules and preserve the directives through validated fixes.
- Collect line coverage for an explicitly launched Python script and merge its
  report with compatible worker results after checking the source inventory.
  Add a coverage.py reference corpus for loop and cleanup branch paths.

## 0.9.0

- Track reaching definitions across loop iterations, compound loop targets,
  `break`, `continue`, and ordinary `finally` suites.
- Add opt-in E702 and E731 checks for statement separators and lambda
  assignments, with Ruff differential fixtures and `noqa` coverage.
- Qualify repeatable worker line coverage against coverage.py. Peaches
  reports worker line coverage and rejects branch and process-tree requests.

## 0.8.1

- Document Homebrew and shell installation alongside the PyPI quickstart.
- Install the published command in an isolated Python environment with the shell installer.

## 0.8.0

- Read the project's declared Python floor in `peaches advise` and the
  configured advice stage. Report grammar and standard-library compatibility,
  conditional modernization opportunities, and installed dependency versions
  whose metadata excludes the floor.
- Build the wheel and source distribution with Evok Build. Peaches itself
  runs on Python 3.12 and newer and can analyze projects targeting older
  versions.

See the [Python compatibility guide](docs/reasoning.md#python-compatibility-and-modernization)
for the supported evidence and limitations.

## 0.7.0

- Run configured syntax, lint, architecture, tests, worker line coverage,
  and advisory analysis with `peaches verify` or `peaches.verify()`.
- Collect stage outcomes, timings, diagnostics, and evidence in one
  versioned report. Test failures and coverage thresholds produce separate
  results. Test execution and advice require explicit configuration.

See the [verification guide](docs/verification.md) for configuration and
supported checks.

## 0.6.0

- Add **Wispsy Core v1**, a versioned profile for syntax and compilation,
  unused names, wildcard imports, selected redefinitions and undefined
  names, literal exports, and trailing whitespace. Inspect effective
  rules and suppressions through the CLI and Python API.
- Run synchronous test functions with supported fixtures and parameters,
  or standard-library unittest suites. Report selected identities,
  outcomes, fixture cleanup, timeouts, and interrupted or incomplete runs.
- Measure line coverage within the test worker, with opt-in joined
  Python threads, line exclusions, thresholds, and compatible-run
  aggregation. Branch and process-tree coverage remain outside the
  supported release.
- Expose conservative lexical, import execution, and local binding
  availability facts. PCH201 can identify repeated traversal and possible
  escape while keeping generator recommendations conditional.

See the [rule guide](docs/rules.md), [test and coverage guide](docs/testing.md),
and [qualification evidence](docs/qualification.md) for the supported
workflows and reference checks. Standard Python installers can install
Peaches independently.
