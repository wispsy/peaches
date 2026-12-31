# Wispsy Core v2 lint implementation plan

Wispsy Core v2 is a versioned Peaches lint policy for Wispsy repositories. Its
first consumer is Evok. The policy will have a deliberately selected rule and
input roster with evidence for every entry. The broader Ruff policy will
remain available as an independent audit, with its full rule and input coverage
tracked separately. The existing [implementation plan](IMPLEMENTATION_PLAN.md)
covers the rest of the Peaches product and the prior release history.

The [Peaches Project](https://github.com/orgs/wispsy/projects/33) tracks delivery.
[PEACH-49](https://github.com/wispsy/peaches/issues/80) remains the parent
qualification effort and [PEACH-37](https://github.com/wispsy/peaches/issues/62)
owns shared semantic facts. Coverage collection is tracked independently in
[PEACH-50](https://github.com/wispsy/peaches/issues/81).

## Starting point

The source policy note captured Peaches main at `55bce78` with the
[Evok Ruff inventory](docs/evok-ruff-profile.json) and Ruff 0.17.6 as the
reference. The following figures are a dated baseline.

| Measure | Baseline |
| --- | ---: |
| Implemented Ruff-code rules | 22 |
| Partial rule mapping | `PCH001` covers part of `W291` |
| Implemented rules active in the pinned Evok policy | 15 of 407 (3.7%) |
| Active Evok rules without an implementation at the checkpoint | 392 |
| Active Evok Pyflakes rules with an implementation | 14 of 40 |
| Active Evok Pyflakes gaps | 26 |

The 15 active implementations were `E722`, `F401`, `F541`, `F601`, `F602`,
`F631`, `F632`, `F634`, `F811`, `F821`, `F822`, `F823`, `F841`, `F842`
and `F901`. The seven additional Ruff codes implemented at the checkpoint
were `E402`, `E701`, `E702`, `E703`, `E731`, `F403` and `F405`.
`PCH001` detects nonblank trailing whitespace outside string content and
has its own Peaches diagnostic identity.

The private [qualification run](https://github.com/wispsy/runner-pilot/actions/runs/52356109420)
passed on Ubuntu x64, macOS arm64 and Windows x64. It compared 91 Evok Python
files, 29 statement fixtures and isolated policy controls with Ruff 0.17.6.
The results cover the compared files, rule behaviors and settings exercised
by that run. Counts of implemented, active, compared and fully qualified
rules are separate measures.

Peaches already has lexical bindings, reference tracking, import execution
and control-flow analysis. The lint foundation includes undefined names and
exports, unused imports and locals, redefinitions, duplicate dictionary keys,
invalid identity comparisons, bare exceptions and statement checks. Discovery
supports Git ignore rules and configured exclusions. Lint supports scoped
suppressions, configurable severity and versioned JSON. Edit planning validates
proposed changes against source and diagnostics. Pinned differential scripts
exercise fixtures and consumer sources.

## Deliver the correctness foundations

### Pyflakes

Cover all 26 missing active Pyflakes codes in the pinned policy. Reuse
parse-py3 syntax and imports, the shared analysis session, and PEACH-37
bindings and flow. Add opt-in rules first. Each slice gets defect fixtures,
passing controls and differential evidence before profile admission.

| Work | Planned codes and boundaries |
| --- | --- |
| Import correctness | `F402`, `F404`, `F406`, `F407`. Cover import shadowing by loop targets, legitimate shadowing, misplaced/nested future imports, unknown features, module docstrings and accepted future options. |
| Percent formatting | `F501`–`F509`. Check malformed format syntax, mapping versus positional arguments, missing or unused keys, argument counts, mixed formats, unsupported conversions and star width/precision. Exercise escapes, literal concatenation, bytes disposition, Unicode positions and dynamic operands. |
| Brace formatting | `F521`–`F525`. Check literal `str.format` syntax, positional and keyword coverage, numbering mode and nested replacement fields. Exercise escaped braces, indexing/attributes, Unicode, star expansion and nonliteral receivers. |
| Starred assignment and control transfers | `F621`, `F622`, `F633`, `F701`, `F702`, `F704`, `F706`, `F707`. Cover starred assignment target limits, invalid print redirection, `break`/`continue`, yield/return scope and bare-except order. Test function and class boundaries, nested scopes, loop `else`, async forms, exceptions and compiler-invalid programs. |
| Existing binding rules | Strengthen `F401`, `F403`, `F405`, `F811`, `F821`–`F823`, `F841` and `F842`. Exercise import aliases and re-exports, local and nonlocal reads, redefinition order, conditional definitions, closures, type-only uses, comprehensions, stubs and dynamic scope. Record intentional differences and their controls. |

The format, starred assignment, print redirection, and control transfer
rules are available by explicit selection. Use the format and statement
boundary differential suites alongside the compiler controls before
admitting these rules to a versioned policy. Binding and declaration
hardening remains tracked by PEACH-65. The [binding evidence ledger](docs/core-v2-binding-evidence.json)
records the tested scope, passing controls and differences for the nine
binding rules. Run `python scripts/qualify_ruff_core.py --bindings --admit F811`
with Ruff 0.17.6. Repeat `--admit` for a candidate roster. The command requires
a defect and passing control for every requested code, runs the fixture
comparison, and emits both tools' locations and exits. These are bounded
admission records for profile selection.

Separate AST recovery from valid executable syntax. Some programs compile to an
AST before CPython rejects them. Preserve required Peaches syntax checks and
test what Ruff can report on each invalid program before exposing additional
findings. Compute format diagnostics from literal structure and AST shapes
without evaluating project code or invoking user-defined formatting. Use
the Python [percent-format](https://docs.python.org/3/library/stdtypes.html#printf-style-string-formatting)
and [brace-format](https://docs.python.org/3/library/string.html#format-string-syntax)
syntax as the language reference.

### Project TOML

Promote the malformed nested `pyproject.toml` control from
`scripts/qualify_evok_ruff.py --controls` into positive Peaches coverage for
`RUF200`. Deliver TOML syntax detection and project schema validation as
independently reviewable slices. The opt-in syntax slice uses parse-toml
0.1.2 or newer across supported hosts. The metadata
slice validates standardized declarations and qualifies the differences from
Ruff. Static metadata findings highlight source keys, and file checks resolve
references against each project root. A same-line `# peaches: ignore[RUF200]`
comment on a highlighted metadata key suppresses that finding and records it
in schema 2. TOML strings, `noqa`, syntax errors and invalid UTF-8 cannot use
this suppression.

- [parse-toml](https://github.com/wispsy/parse-toml) owns project syntax parsing
  and provides structured source locations, error codes and resource limits.
  The 0.1.2 release supports Python 3.12 and newer.
- Peaches owns source discovery, project schema validation and SPDX
  expressions. Use Evok’s packaging primitives for versions, specifiers,
  requirements and normalized names in project lint and Python-version
  advice. Use Packaging as the reference for differential qualification.
  Check syntax and table types first, then
  `[build-system]`, `[project]` names, versions, dynamic metadata,
  dependencies, entry points, readme, authors and licensing. Pin the
  applicable packaging specification and compare the reference’s actual
  scope, including dependency groups where applicable.
  [Pyproject specification](https://packaging.python.org/en/latest/specifications/pyproject-toml/)
- Distinguish a project file being linted from a broken active Peaches
  configuration. Test malformed root and nested files, alternate config
  paths, explicitly selected files, traversal exclusions, valid tool-only
  files, dynamic metadata, multi-project workspaces, encoding, ordering,
  code and spans. Emit normal lint results for lint findings and preserve
  actionable configuration failures.
- Start with read-only validation. Keep TOML discovery scoped to requested
  inputs and active TOML rules. Verify that Python-only commands retain
  their file and report contracts.

### Follow-on rule families

| Order | Work | First evidence |
| --- | --- | --- |
| 1 | Import sorting (`I001`) | Grouping, aliases, comments, relative imports, first/third party classification, project roots, stubs and side-effect-sensitive ordering. Start with diagnostics. |
| 2 | Bugbear (`B`) | Rank rules by likely defects and noise. Begin with deterministic checks such as mutable defaults or loop capture where existing evidence supports them. |
| 3 | Security (`S`) | Select high-value defensive checks. Verify resolved imports, test-versus-production exceptions and safe alternatives with synthetic fixtures. |
| 4 | Async correctness (`ASYNC`) | Resolve supported async libraries and aliases, account for task and function scope, and test blocking/cancellation cases with explicit uncertainty. |
| 5 | Simplification, typing and modernization | Prioritize low-noise `SIM` and collection checks, then version-aware `UP` and stub-aware `PYI`. |
| 6 | Remaining Ruff and Pylint families | Rank all remaining codes from the checked-in inventory and split selected groups into small batches. Record explicit audit-only or deferred disposition by code. |

Select by severity, recurrence in Wispsy code, analysis cost, confidence,
ease of suppression and whether the behavior already has a required syntax
diagnostic. Use a family to organize delivery and select individual codes
for the versioned gate.

PEACH-67 adds opt-in `I001` checks for module-level import blocks, including
group spacing, aliases, explicit first-party source roots, and relative
imports. The first slice provides diagnostics only. The
[rule scope](docs/rules.md#opt-in-import-sorting) and pinned Ruff comparison
record the boundaries for comments and guarded blocks. Edit admission
remains tracked by PEACH-74.

`B006` and `B039` are opt-in diagnostics for direct mutable argument and
`ContextVar` defaults. The selected scope covers mutable literals,
comprehensions, and known built-in and `collections` constructor identities.
Dynamic factories, compound expressions, lambda defaults and stub argument
defaults remain outside this scope. `B006` reports a mutable object even through a read-only type
annotation because the annotation leaves the shared object intact. Run
`scripts/qualify_ruff_core.py --bugbear-evidence` with Ruff 0.17.6 for measured
locations and exits. PEACH-68 adds literal attribute calls (`B009`, `B010`) and
late reads of explicit loop targets (`B023`). Their [rule scope](docs/rules.md#opt-in-bugbear-checks)
covers resolved builtins and direct callback captures. B013, B014 and B029
check singleton, repeated, and empty exception tuples. The differential records
the conservative treatment of dynamic exception types by B014. Additional
Bugbear codes remain in the Evok policy inventory for later selection.

`S102` diagnoses statically resolved calls to built-in `exec`, including
explicit aliases. Dynamic namespace and conditional import boundaries are
recorded in `scripts/qualify_ruff_core.py --security-evidence`. `S110` and
`S112` are opt-in diagnostics for broad exception handlers whose
only statement is `pass` or `continue`. The checks recognize bare handlers,
built-in `Exception` and `BaseException`, and resolved aliases in exception
tuples. Narrow handlers and handlers that log, raise or otherwise act stay
outside the check. Run `scripts/qualify_ruff_core.py --security` with Ruff
0.17.6 for the diagnostic and passing controls. Together these three codes
cover the S-family roster in the pinned Evok policy.

PEACH-70 implements opt-in diagnostics for the ten ASYNC codes in the pinned
Evok policy. The rules cover cancellation scopes, selected discarded Trio
coroutines, literal Trio and AnyIO sleeps, and resolved blocking HTTP, process,
file, and sleep calls. `scripts/qualify_ruff_core.py --async-calls` compares
diagnostic locations and exits with Ruff 0.17.6. The checks preserve uncertainty
for dynamic receivers, deferred bodies, and coroutines stored for later use.
See [the rule reference](docs/rules.md#opt-in-async-checks) for the supported APIs.
PEACH-60 includes the measured [async evidence](docs/qualification.md#async-rule-evidence)
and reports the implemented slice separately from the Core profile roster.

PEACH-71 starts simplification with `SIM101`–`SIM103`, `SIM208`, `SIM210`,
and `SIM211`. The
[rule scope](docs/rules.md#opt-in-simplification-checks) covers adjacent
type checks, nested conditions, boolean returns, and boolean expressions. Run
`scripts/qualify_ruff_core.py --simplification-evidence` with Ruff 0.17.6 for
the measured controls and intentional differences for dynamic type-check
subjects and double negation in value-producing expressions.

## Complete the policy contract

### Configuration and discovery

Define the precedence of CLI flags, explicit config, nearest project
configuration, inherited configuration and profile defaults. Specify
path resolution for globs and relative roots, extension versus replacement
semantics, unknown/conflicting settings and cyclic inheritance. Expose the
effective configuration and rule inventory without loading project Python.

An active config may set `extend` under `[tool.peaches.lint]` to inherit
another TOML file's lint settings. Relative paths resolve from the declaring
config. Each child key replaces the inherited key, including ignore arrays
and severity or per-file tables. A child profile or selection replaces either
kind of inherited selection. Per-file globs resolve from the config that
declared the effective table. Cycles and missing parent files are invocation
errors. Source discovery and target settings come from the active config
and CLI, and `lint --isolated` bypasses the configuration chain.

Lint and rule inventory choose one configuration for the invocation, using
`--config` or the nearest `pyproject.toml` from the working directory upward.
Other `pyproject.toml` files encountered in a walk are lint inputs. An
explicit rule selection overrides `select` and `per-file-select`. Rule codes
and whole family names can select or ignore rules. Exact code severities
take precedence over family severities. All matching per-file ignores apply.
For per-file selection and grammar targets, an exact path wins, followed by
the glob with most literal characters and then descending lexical order.
Patterns use `/` and are relative to their declaring config. An explicit
target wins over per-file and global targets. `project.requires-python`
provides advisory evidence and does not select the lint grammar.

Support rule selectors and exact code precedence, severity, ignores,
per-file selections and ignores, per-file target versions and the project
Python declaration. Exercise nested directories, explicit overrides,
force-exclude, Git ignore and negation behavior, paths outside project roots
and Windows separators. Preserve v1 profile semantics. Treat the parser host
and analysis target as separate values and report unsupported target requests.

Qualify inline and file-wide directives, multiline anchoring, code lists,
invalid and unknown codes, blanket ignores and unused suppressions. Define
which absent rules can make a suppression unused and how overlapping
directives are attributed before enabling enforcement.

Set `unused-suppressions = "warning"` in the lint table to report `PCH002`
for unused Python directives. Use `info` or `error` to change its severity.
Inline directives take precedence over file-wide directives, in source order
within each scope. The audit considers enabled rules only and skips files
with syntax errors. Blanket directives count as used if they suppress any
finding. Schema 2 retains suppressed findings when auditing is active.

### Inputs and diagnostics

| Input | Delivery decision |
| --- | --- |
| `.py` and `.pyi` | Required. Qualify grammar, binding and stub-specific behavior for each selected target. |
| `pyproject.toml` | Required for the project validation slice. Promote to Core v2 once its input and schema checks qualify. |
| `.ipynb` | Inventory now. Evaluate Python cells, notebook metadata, cell offsets and unsupported magic. Keep audit coverage until admitted. |
| Markdown | Inventory now. Measure applicable Ruff behavior on fenced code and positions. Record limitations before any inclusion. |
| `ruff.toml` and `.ruff.toml` | Inventory for broad audit and migration behavior. Keep the Peaches config-loading contract explicit. |
| Explicit files, directory walks and stdin | Qualify path filtering, explicit-file precedence, stdin filename/target settings and no-input outcomes. Enumerate supported combinations. |

Qualify the exact command contract used by CI and machine callers.
Exercise file identity, stable ordering, severity, messages, start and end
spans, Unicode character versus UTF-8 byte coordinates, CRLF, syntax and
I/O failures, JSON schemas, output streams and exit codes. Define success,
findings, and invocation/configuration failures, including warnings and
empty selection. Record intentional differences from the independent
reference with fixtures that demonstrate both outcomes.

For Evok's gate, explicitly pass both `pyproject.toml` and
`packages/evok-build/pyproject.toml` alongside the Python directories. A
Python-directory-only invocation cannot exercise either project file. The
project-file acceptance command is
`python scripts/qualify_evok_ruff.py --project-inputs /path/to/evok`. It reads
the committed Evok tree, verifies both report entries and injects defects in a
temporary copy. With `lint --isolated`, the root project is an ordinary lint
input, and malformed TOML produces an `RUF200` finding and exit 1. An invalid
active configuration produces exit 2 and a diagnostic on stderr. Explicit
notebook, Markdown and Ruff configuration files are currently rejected as
unsupported lint inputs and stay in the independent audit.

The lint CLI also accepts `-` as its only path, using `stdin.py` or
`--stdin-filename` for input type, effective policy and report identity.
The installed contract compares path and stream reports for a Latin-1 stub
with CRLF, exercises per-file target and force exclusion, and verifies
TOML syntax errors, warning-only success, and invalid input combinations.

### Fixes and formatting

Qualify read-only findings first. Classify edits by their effects and verify
safe and explicitly opted-in unsafe edits independently. Exercise expected
text, stale-source checks, overlap handling, conflict ordering, suppression
anchors, source encoding, newline preservation, AST or semantic equivalence
where required, post-edit lint behavior, repeat application and failure
without partial writes within a file.

Plan the formatter as its own project milestone. Define supported grammar,
comments/pragmas, encoding, wrapping, newline behavior and check/write
semantics. Require independent fixtures and second-pass idempotence.
Evok uses `ruff check .`, so its first lint migration has no formatter prerequisite.

## Evidence and adoption

The [Core v2 candidate roster](docs/core-v2.md) records the exact selected
rules, inputs and default severities. Its installed CLI comparison is
`scripts/qualify_core_v2.py`.

1. Record the pinned consumer revision, reference executable/version,
   effective settings, enabled codes and input inventory. Report implemented
   mappings, partial mappings and gaps independently of comparison results.
   Keep the broad Ruff audit pinned and independently runnable.
2. For each candidate rule or policy behavior, capture the accepted scope,
   defective fixtures, nearest passing controls, suppression/override
   controls, locations and any explicit differences. Include a negative
   control for the harness or gate itself. Retain raw findings and exit
   outcomes when normalizing coordinates or diagnostic IDs.
3. Run focused developer checks, the relevant Peaches suite and pinned Ruff
   comparisons on fixtures and consumer sources. Qualify installed wheel
   and source distributions on supported runtimes. Capture exact source and
   tree identity and receipts on private Ubuntu, macOS and Windows runners.
   Use a clean consumer scan as one check alongside defect injections.
4. Freeze the candidate rule roster, input set, severity, supported settings,
   exceptions and versioned output. Make it explicitly selectable and qualify
   it in the same CLI entry point the consumer will use. Each included rule
   needs evidence and a defined disposition for known gaps.
5. Run candidate and broad Ruff side by side on pinned Evok source and
   representative defective changes. Triage differences by rule, input,
   severity, configuration and policy intent. Make a separate consumer PR
   for the gate switch and verify the final merged commit. Keep a documented
   rollback to the previous gate and a runnable broad Ruff audit.
6. Extend adoption one repository at a time. Broader Ruff parity, formatting,
   release publication and coverage-tool replacement have independent gates.

## Delivery queue

| Task | Scope | Dependencies |
| --- | --- | --- |
| [PEACH-59](https://github.com/wispsy/peaches/issues/190) | Plan Wispsy Core v2 and link its delivery queue | None. |
| [PEACH-60](https://github.com/wispsy/peaches/issues/191) | Account for Ruff policy coverage by rule and input | PEACH-59 for the published acceptance contract. |
| [PEACH-61](https://github.com/wispsy/peaches/issues/192) | Complete Pyflakes import correctness | #62 for binding facts and PEACH-73 for compiler recovery where necessary. |
| [PEACH-62](https://github.com/wispsy/peaches/issues/193) | Check Pyflakes percent-format strings | PEACH-60 for evidence admission. |
| [PEACH-63](https://github.com/wispsy/peaches/issues/194) | Check Pyflakes brace-format strings | PEACH-60 for evidence admission. |
| [PEACH-64](https://github.com/wispsy/peaches/issues/195) | Check starred assignments and invalid control transfers | #62 and PEACH-73 for binding and diagnostic behavior as applicable. |
| [PEACH-65](https://github.com/wispsy/peaches/issues/196) | Qualify Pyflakes binding and declaration boundaries | #62, PEACH-60 and the import work in PEACH-61. |
| [PEACH-66](https://github.com/wispsy/peaches/issues/197) | Validate pyproject.toml with RUF200 | PEACH-73 for the input and reporting contract. Syntax-first implementation can proceed separately. |
| [PEACH-67](https://github.com/wispsy/peaches/issues/198) | Qualify import sorting with I001 | PEACH-72 policy and PEACH-74 for edit admission. |
| [PEACH-68](https://github.com/wispsy/peaches/issues/199) | Qualify selected Bugbear checks | PEACH-60 and #62 where semantic facts are required. |
| [PEACH-69](https://github.com/wispsy/peaches/issues/200) | Qualify selected security lint checks | PEACH-60, PEACH-72 and #62 where applicable. |
| [PEACH-70](https://github.com/wispsy/peaches/issues/201) | Qualify selected async correctness checks | PEACH-60 and #62 where applicable. |
| [PEACH-71](https://github.com/wispsy/peaches/issues/202) | Prioritize simplification, typing and remaining Ruff families | PEACH-60, PEACH-72 and PEACH-73. |
| [PEACH-72](https://github.com/wispsy/peaches/issues/203) | Implement hierarchical lint policy and suppression accounting | PEACH-60. Reuse existing discovery and lint policy. |
| [PEACH-73](https://github.com/wispsy/peaches/issues/204) | Qualify lint inputs, diagnostics and process exits | PEACH-60. Coordinate with PEACH-66 and PEACH-72. |
| [PEACH-74](https://github.com/wispsy/peaches/issues/205) | Qualify safe and unsafe lint edits | Each producing rule, PEACH-72 and PEACH-73. |
| [PEACH-75](https://github.com/wispsy/peaches/issues/206) | Design and independently qualify Python formatting | PEACH-73 and PEACH-74. |
| [PEACH-76](https://github.com/wispsy/peaches/issues/207) | Freeze and qualify Wispsy Core v2 | PEACH-60, PEACH-61–PEACH-73 for selected scope. Broad audit coverage is tracked separately. |
| [PEACH-77](https://github.com/wispsy/peaches/issues/208) | Adopt the qualified Wispsy Core v2 gate and retain the Ruff audit | PEACH-76 and #80. Formatting and package publication are independent. |
| [PEACH-78](https://github.com/wispsy/peaches/issues/230) | Unify project TOML parsing and adopt shared packaging primitives | [parse-toml Python 3.12](https://github.com/wispsy/parse-toml/issues/9), [shared primitives](https://github.com/wispsy/evok/issues/198), and PEACH-79 for full dependency removal. |
| [PEACH-79](https://github.com/wispsy/peaches/issues/234) | Qualify SPDX license expression validation | Inventory first-party support and qualify against the SPDX data and `packaging`. |

The first batch lands this plan, makes the pinned coverage inventory
reproducible, and starts the opt-in percent and brace format-string checks.
The subsequent correctness batch can pick up import validation, starred
assignments and provable format argument errors while the TOML and policy
input contracts are qualified. Track open rules under their family issues
until the family’s acceptance criteria are satisfied.
