# Changelog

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
