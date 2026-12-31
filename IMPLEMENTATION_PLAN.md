# Peaches implementation plan

Peaches is a programmable system for understanding and verifying Python software. It has four equally important capabilities:

- **Verification** checks correctness, consistency, and architectural policies.
- **Reasoning** explains the evidence for findings and the conditions under which an alternative makes sense.
- **Optimization** evaluates computational cost and resource use, supported by static evidence and repeatable measurements.
- **Testing** executes software explicitly and records whether its observed behavior meets expectations.

Track scope, acceptance criteria, dependencies, and progress in the [Peaches GitHub Project](https://github.com/orgs/wispsy/projects/33). This plan records the product and architecture decisions that the issues implement.

The [Wispsy Core v2 lint plan](IMPLEMENTATION_PLAN_2.md) defines the current lint policy, qualification and adoption work.

## Checker alpha

`peaches 0.2.0a1` established the `peaches` distribution, import, and command names. Python 3.12 is the minimum supported version. The first-party `parse-py3` library is the only runtime dependency.

- `peaches.check(paths)` and `peaches check` verify syntax and collect static import sites from Python files and directories, including `.pyi` stubs. `peaches inspect` displays import sites. These operations read and compile source for analysis without importing or executing it.
- `--json` emits the schema-1 report in UTF-8. The API and JSON report expose half-open source spans with one-based lines and zero-based UTF-8 byte columns. The CLI exits 0 for a successful check, 1 for a source diagnostic, and 2 for invalid inputs or an I/O error.
- The parser's optional target grammar uses the running interpreter's best-effort approximation. Report that mode distinctly from host compilation. Exact target compatibility requires tests under the target interpreter.
- The wheel and sdist use the indexed parser. Release qualification covers clean installs, the Linux, macOS, and Windows CI matrix, distribution metadata, and PyPI Trusted Publishing.

## Architecture

| Responsibility | Contract |
| --- | --- |
| Source and syntax | `parse-py3` owns encoding, source coordinates, tokens, native ASTs, compile diagnostics, and static import sites. Peaches owns project discovery, configuration, and orchestration. |
| Shared analysis | Each run traverses its selected files once. The parser supplies source, syntax, tokens, and import sites. Peaches computes additional facts on demand and shares them within a source context. Project-wide passes retain compact records for resolution. Expose read-only query interfaces as their semantics stabilize. |
| Rule evaluation | Rules are explicitly registered Python callables with stable IDs, severity defaults, and declared analysis requirements. Importing a registered rule runs trusted Python code. Keep rule loading explicit and leave target source as data. |
| Diagnostics | Use a common record for rule ID, severity, message, source span, explanation, evidence, related locations, and optional edits. Report syntax errors, target-version incompatibility, correctness findings, and style findings as distinct categories. Publish a versioned JSON schema and examples before consumers depend on new fields. |
| Source edits | Use token-aware spans against original source and validate applies through the same analysis layer. Preview edits as deterministic diffs. Reject stale or overlapping edits, preserve encoding and newline conventions, and compile and recheck before writing. Make unsafe changes opt-in. |
| Consumers | The Python API owns behavior. CLI, JSON, and future editor and terminal adapters consume the same reports. Dynamic test execution would have an explicit entry point and its own execution model. |

Keep the core pure Python with a small first-party dependency surface. Evok owns environment and interpreter selection. Astree can consume or expose structural views where that reduces duplicate work. Carets and Escape Colors belong in optional presentation adapters. Keep Hidden Moves, Enforce Type, and other ecosystem integrations opt-in and driven by a concrete consumer.

## Foundation delivery

| Checkpoint | Work | Exit criteria |
| --- | --- | --- |
| Installable syntax alpha | [PEACH-04](https://github.com/wispsy/peaches/issues/7) roadmap, [PY3-02](https://github.com/wispsy/parse-py3/issues/3) parser release, [PEACH-05](https://github.com/wispsy/peaches/issues/8) checker release | Wheel and sdist resolve from PyPI; fresh installs reproduce the documented library and CLI behavior. |
| Static analysis foundation | [PEACH-06](https://github.com/wispsy/peaches/issues/9) source selection and target grammar, [PEACH-07](https://github.com/wispsy/peaches/issues/10) diagnostic contract, [PEACH-08](https://github.com/wispsy/peaches/issues/11) shared file analysis | Stable discovery with explicit configuration precedence, tested source spans and report fixtures, and parse-once behavior for multiple consumers. |
| Programmable linting | [PEACH-09](https://github.com/wispsy/peaches/issues/12) public rule API, [PEACH-10](https://github.com/wispsy/peaches/issues/13) curated initial rules | A separately packaged rule can be explicitly enabled and returns the same ordered diagnostics in Python and JSON. Fixtures cover rule selection, diagnostic locations, and rule failures. |
| Project and architecture analysis | [PEACH-11](https://github.com/wispsy/peaches/issues/14) import graph, [PEACH-12](https://github.com/wispsy/peaches/issues/15) architecture policies | Source roots and relative imports resolve deterministically. Fixtures distinguish local, external, and unresolved edges. A Wispsy repository can run a configured dependency policy and inspect evidence for violations and cycles. |
| Edits and adoption | [PEACH-13](https://github.com/wispsy/peaches/issues/16) safe fix previews and apply, [PEACH-14](https://github.com/wispsy/peaches/issues/17) compatibility and editor adoption | Authorized safe edits are minimal, validated, and idempotent. Compatibility claims come from differential fixtures. Performance and editor work follow measured use. |
| Verification foundation alpha | [PEACH-15](https://github.com/wispsy/peaches/issues/29) roadmap, [PEACH-16](https://github.com/wispsy/peaches/issues/30) rule policy, [PEACH-17](https://github.com/wispsy/peaches/issues/31) suppressions, [PEACH-18](https://github.com/wispsy/peaches/issues/32) qualification and publication | Lint and fix use the same rule policy. PyPI publishes the qualified wheel and sdist for `0.2.0a2`, with repeatable timing measurements recorded alongside the release. |
| Edit validation alpha | [PEACH-19](https://github.com/wispsy/peaches/issues/34) mixed edits, [PEACH-20](https://github.com/wispsy/peaches/issues/35) finding locations, [PEACH-21](https://github.com/wispsy/peaches/issues/36) suppression anchors, [PEACH-22](https://github.com/wispsy/peaches/issues/37) qualification and publication | Independently validate the safe subset, detect findings introduced at a new site, and preserve inline suppression sites across rule-driven edits. |

The second alpha carries the programmable lint, architecture, and edit work into a published release, along with built-in rule selection, severity, and scoped lint suppressions. Preserve explicit paths, existing JSON schemas, and the opt-in boundary for trusted Python rules. Document overlapping Ruff codes only when meaning, location, and behavior have been checked.

## Roadmap

These milestones describe intended capabilities. GitHub issues carry the scope and acceptance criteria for individual deliveries.

| Milestone | Focus | Intended outcome |
| --- | --- | --- |
| 0.2 | Verification foundation | Qualify syntax checks, programmable lint, dependency policies, and validated edits. Establish a performance baseline. |
| 0.3 | Semantic understanding | Add bindings, references, import phases, and control flow through shared, demand-driven analysis. |
| 0.4 | Reasoning and advice | Represent observations, evidence, assumptions, inferences, consequences, and conditional alternatives in queryable assessments. |
| 0.5 | Test execution | Qualify the `unittest` and native function backends with shared discovery options, subprocess execution, test events, and reports. Use Peaches and Evok as real-suite qualification targets. |
| 0.6 | Performance and coverage | Qualify profiling and benchmarking, measurement provenance, and coverage collection. Stage coverage reporting after instrumentation and source attribution are confirmed. |
| 0.7 | Unified verification | Combine static and dynamic results in a configured workflow. Retain import and coverage evidence for test prioritization. |
| 0.8 | Python compatibility advice and replacement qualification | Explain version compatibility and modernization from the project's Python declaration in [PEACH-58](https://github.com/wispsy/peaches/issues/120). Track lint, formatting, and migration qualification in the Project. |
| 0.9 | Developer integration | Qualify incremental editor analysis, LSP, and terminal presentation with real consumers. |
| 1.0 | Stable verification platform | Qualify supported APIs, contracts, and deployment workflows. |

### Proposed semantic milestones

| Checkpoint | Intended outcome |
| --- | --- |
| 0.3.0a1 | [Shared analysis sessions](https://github.com/wispsy/peaches/issues/38), [compact import graph facts](https://github.com/wispsy/peaches/issues/40), [performance qualification](https://github.com/wispsy/peaches/issues/41), and [alpha publication](https://github.com/wispsy/peaches/issues/42). |
| 0.3.0a2 | Symbols, declarations, and [binding resolution](https://github.com/wispsy/peaches/issues/43). |
| 0.3.0a3 | References, usage, and the foundations for tracking when objects may escape a scope. |
| 0.3.0a4 | Import execution phases and dependency graphs informed by those phases. |
| 0.3.0a5 | Control-flow and initial data-flow analysis. |
| 0.3.0 | Public semantic API qualification and pilot adoption. |

References should identify source sites and established or possible targets.
Resolution should distinguish established targets, multiple candidates,
conditions, runtime-dependent behavior, and unresolved references. Measure
startup, analysis time, peak memory, and time to first diagnostic. Include
configured workloads, repeated analysis in one process, and counts for
relevant tree traversals when introducing shared passes.

### Reasoning and advice in 0.4.0

[PEACH-27](https://github.com/wispsy/peaches/issues/43) makes lexical
declaration and binding facts available to rules as an opt-in analysis.
[PEACH-28](https://github.com/wispsy/peaches/issues/45) establishes the
public assessment records. [PEACH-29](https://github.com/wispsy/peaches/issues/48)
uses them to describe the costs and conditions of streaming a direct list
comprehension in a loop. [PEACH-30](https://github.com/wispsy/peaches/issues/46)
exposes the same assessments in Python and through `peaches advise`, and
[PEACH-31](https://github.com/wispsy/peaches/issues/47) qualifies the release.

The direct-iteration advisory uses syntax evidence. Advising on collections
assigned to names remains dependent on reference and usage analysis.
Import phases, broader reference resolution, and control-flow and
data-flow analysis remain in the semantic roadmap. The existing diagnostic
schemas carry syntax, lint, and architecture outputs. Advice has a separate
report contract and keeps runtime claims conditional or unknown unless
there is measurement evidence.

### Reasoning qualification in 0.4.1

[PEACH-32](https://github.com/wispsy/peaches/issues/54) verifies assessment
references and installed advice. [PEACH-33](https://github.com/wispsy/peaches/issues/55)
lets Python callers register advisory evaluators. Built-in advice reads the
session AST directly, and external evaluators receive isolated tree snapshots.
[PEACH-34](https://github.com/wispsy/peaches/issues/56) adds loop-specific
evidence to PCH201 and makes keeping the eager list an explicit alternative.
[PEACH-35](https://github.com/wispsy/peaches/issues/57) qualifies lexical
bindings against CPython's symbol tables.

### Next verification milestones

- [PEACH-37](https://github.com/wispsy/peaches/issues/62) continues reference
  resolution, import phases, control flow, data flow, and effect analysis.
  Use those facts to establish when PCH201's producers and consumers share
  state, which exits and exceptions can propagate, and which objects may be
  retained. PCH201 uses unique reaching definitions to follow simple local
  copies and tuple literals carrying loop items into attribute and item stores,
  direct call arguments, returns, and yields. CPython fixtures check object
  identity alongside the advice evidence. Lambda defaults can capture an item
  when a function is created, including in a directly passed or returned lambda.
  Deferred reads through nested functions and lambdas can identify a
  late-bound cell assigned from a produced item. The value at invocation,
  mutable containers, and callee behavior remain open. Evaluate a shared node
  index when repeated traversals show a measurable cost.
- [PEACH-38](https://github.com/wispsy/peaches/issues/63) introduces the 0.5
  `unittest` backend. Establish discovery, filtering, process lifecycle,
  worker events, and structured reporting so `peaches test tests/` can run
  Peaches' own suite. Keep process startup, timeouts, and termination usable
  by later profiling and benchmark commands.
- [PEACH-39](https://github.com/wispsy/peaches/issues/64) delivered bounded
  profiling, benchmark, and memory workloads. Record each measurement's
  metric, value, unit, workload and environment identifiers, source revision,
  and sample count. Keep measurement provenance separate from claim certainty
  so reports can compare only results with matching conditions.

### Test execution in 0.5.0

[PEACH-40](https://github.com/wispsy/peaches/issues/67) supplies subprocess
lifetime management for dynamic consumers. [PEACH-41](https://github.com/wispsy/peaches/issues/68)
uses standard-library discovery and suite execution in one interpreter so
unittest controls module and class fixtures. [PEACH-42](https://github.com/wispsy/peaches/issues/69)
exposes a Python API, schema-1 reports, and JSON Lines events.
[PEACH-43](https://github.com/wispsy/peaches/issues/70) tests the installed
entry point by running Peaches' own suite from both distributions.

### Native testing in 0.5.x

[PEACH-44](https://github.com/wispsy/peaches/issues/75) adds native
function collection, argument expansion, and exception assertions.
[PEACH-45](https://github.com/wispsy/peaches/issues/76) resolves fixture
dependencies and manages test-scoped resources. [PEACH-46](https://github.com/wispsy/peaches/issues/77)
adds temporary paths, patching, and output capture. Both backends share the
worker lifecycle, selection, timings, events, and report formats.

[PEACH-47](https://github.com/wispsy/peaches/issues/78) qualifies Evok's
tests against pytest, including the `wheel_index` dependency chain and
failure cleanup. [PEACH-48](https://github.com/wispsy/peaches/issues/79)
qualifies installed artifacts and incorporates the adoption gates below.

### Wispsy self-hosting qualification

Wispsy's next organizational goal is development independence, with Evok,
Evok Build, and Peaches managing environments, builds, linting, and tests.
The broader sequence starts with runtime independence and continues through
development, deployment, and evidence-based development work.

| Track | Qualification gate |
| --- | --- |
| Advisory pilot | Run Peaches syntax, lint, architecture, and advice alongside Evok's existing checks. Keep the package and build-backend source roots distinct. |
| Test execution | Keep running Peaches' own unittest suite. Compare Evok's full discovered inventory, case expansion, results, and cleanup with pytest in a disposable migration. Use the same gate on Evok's supported CI matrix before switching its test command. |
| Lint | Build differential lint reports for [PEACH-49](https://github.com/wispsy/peaches/issues/80) after reference and usage analysis. Qualify undefined names (`F821`), unused imports and bindings (`F401`, `F811`, `F841`), wildcard and future imports, import placement (`E402`), statement style (`E701`, `E702`, `E731`), and `noqa` compatibility. Evok's current gate runs `ruff check`. |
| Coverage | [PEACH-50](https://github.com/wispsy/peaches/issues/81) qualifies line and branch attribution, subprocess behavior, and stable totals against pytest-cov. Existing coverage stays active through parity. |
| Workspace tooling | [PEACH-51](https://github.com/wispsy/peaches/issues/82) follows [Evok's workspace migration](https://github.com/wispsy/evok/issues/65). Qualify native environments, script, module and executable entry points, locking, workspace builds, installed dependency verification, and isolated wheel and sdist installs. Keep external tools available for independent compatibility checks. |

Peaches 0.6 release gates include reference and usage facts, rule qualification
with intentionally defective inputs, and test accounting across the supported
interpreters. The Evok workspace pilot exercises lock replay and artifact
production, and keeps the independent bootstrap documented. Coverage and the
full configured Ruff profile require their own differential results before
switching the corresponding CI gates. Broader interpreter and platform
management can follow the Evok build and compatibility milestones.

[PEACH-37](https://github.com/wispsy/peaches/issues/62) starts with source
name reads and lexical lookup ownership. Import phases, runtime availability,
and control flow determine the next set of possible-target and usage facts.

Peaches owns unittest qualification and Evok owns the native fixture
pilot. Use Pretty Notebook for project analysis, parse-py3 for syntax and
semantic fixtures, serve-asgi for behavioral and performance workloads,
and Evok Build for packaging interoperability. See the
[Evok qualification results](docs/qualification.md#evok-qualification-for-native-tests).

### Reasoning and execution boundaries

Static commands treat target source as data. Test, profiling, and benchmark commands explicitly run trusted target code in a separate execution lifecycle. Subprocesses isolate interpreter state. Dynamic results can share source locations, evidence, identities, and report contracts with static findings.

Assessments will distinguish established source facts, conditional inferences, measurements, and unknowns. Alternatives can carry expected benefits, costs, preconditions, risks, and optional edits. For example, switching a list comprehension to a generator can reduce peak memory when consumers retain a bounded number of values. Exception timing and evaluation order can change, and speed on a real workload requires measurement. Keep deeper analysis opt-in and measure startup, full-project work, and changed-file work separately.

Explore retaining engineering decisions as structured evidence. A suppression,
an acknowledgment, a rationale, a policy exception, and an assumption each
carry different meaning. Source evidence could later show whether a rationale
still holds after the implementation changes.

Keep a single repository and distribution. Establish subsystem boundaries as each develops and preserve existing public imports as internals move. Analysis should share immutable facts and compute them on demand. Stage resource improvements against measurements before adding workers, cache invalidation, or native acceleration.

### Ruff replacement

#### Peaches 0.6 product release gate ledger

| Gate | State | Evidence or remaining work |
| --- | --- | --- |
| Lexical name and import usage | Regression-tested | `tests/test_bindings.py` compares CPython scope facts and exercises import execution contexts, type-checking guards, shadowing and conservative function-local binding availability. Broader control-flow analysis remains tracked in [PEACH-37](https://github.com/wispsy/peaches/issues/62). |
| Wispsy Core v1 | Independently qualified for the fixture corpus | `scripts/qualify_ruff_core.py` runs the versioned profile against the pinned Ruff reference. The profile reports its rule inventory and validates supported configuration. |
| Test execution | Adopted for Peaches development | `scripts/qualify_evok.py` compares identities, outcomes, and deliberate failure cleanup against pytest on Evok `5527e88`. `tests/test_test_coverage.py` also checks interruption and incomplete identities. Evok retains pytest in its required jobs while the native runner is qualified from candidate wheels. |
| Worker line coverage | Independently qualified for main-thread lines, line exclusions, and joined threads | `scripts/qualify_line_coverage.py` compares executed lines, missing lines, and explicit line exclusions with coverage.py. The coverage status identifies the measured scope and incomplete runs. The [Evok comparison](docs/qualification.md#evok-line-coverage-comparison) verifies the installed candidate. Branches, `pragma: no branch`, and subprocess measurement remain consumer adoption gates in [PEACH-50](https://github.com/wispsy/peaches/issues/81). |
| Matched performance | Independently reproducible baseline and candidate | [Matched semantic and lint performance](docs/qualification.md#matched-semantic-and-lint-performance) records exact revisions, medians, ranges and peak RSS. The bounded PCH201 and provenance work is complete in [PEACH-39](https://github.com/wispsy/peaches/issues/64). |
| Published compatibility | Candidate qualification | Qualify the exact 0.6 wheel and sdist with the declared parse-py3 dependency and reciprocal Evok artifacts. |

#### Consumer adoption and broader compatibility

Evok retains its full Ruff policy while qualifying Wispsy Core as an
additional required check. The existing Ruff inventory records the residual
policy for [PEACH-49](https://github.com/wispsy/peaches/issues/80).
Branch and subprocess coverage require independent evidence before
replacing coverage.py or pytest-cov ([PEACH-50](https://github.com/wispsy/peaches/issues/81)).
Broader rule compatibility and general pytest plugin support are separate
work from the bounded product release.

| Level | Qualification |
| --- | --- |
| Organizational | Wispsy projects can remove Ruff from their workflows after qualifying their own rules, suppressions, CI reports, and source selection. |
| Linter | General Python projects can migrate from `ruff check` with documented rule, configuration, suppression, and import behavior. |
| Complete | Formatting and editor integration are also qualified for migration. |

Qualify organizational adoption first. Compatibility profiles, hierarchical configuration, broader file formats, and standardized CI reports belong in the roadmap as evidence-backed follow-ups.

Begin adoption with advisory runs alongside existing checks. As rule catalogs
grow, add rule inventory and resolved configuration inspection so users can
distinguish inactive rules, unknown IDs, and unused suppressions. Extend
reports to distinguish findings, advisories, and verified properties.

## Verification and later scope

- Use focused fixtures for encodings, newline variants, syntax and compile-only errors, import aliases, relative and conditional imports, and source that would have visible side effects if executed.
- Check project discovery on the supported operating systems, including overlapping roots, symlinks, ordering, and file exclusions. Pin report examples so JSON coordinates and exit behavior stay predictable.
- Use a representative Wispsy repository as the architectural linting pilot. Start with explained, advisory findings and promote a policy to required CI after its false positives have been reviewed.
- Run repeatable adoption measurements with each milestone. Treat performance goals as provisional until equivalent workloads, rules, and hardware establish a comparison. Qualify changed-file and persistent-session performance independently.

## Reasoned collection and iteration optimization

The next milestone extends `peaches advise` with evidence about when
materializing a collection pays off. [PEACH-37](https://github.com/wispsy/peaches/issues/62)
owns the semantic facts. The Peaches project tracks acceptance and
dependencies under the milestone.

1. [PEACH-81](https://github.com/wispsy/peaches/issues/295) defines task,
   private batch and installed-artifact qualification.
2. [PEACH-82](https://github.com/wispsy/peaches/issues/296) extends PCH201
   with local alias, mutation and retention evidence.
3. [PEACH-83](https://github.com/wispsy/peaches/issues/297) covers reducer
   calls, with CPython checks for results, order, short-circuiting and errors.
4. [PEACH-84](https://github.com/wispsy/peaches/issues/298) extends facts
   for bounded local calls and closures. [PEACH-85](https://github.com/wispsy/peaches/issues/299)
   uses the facts to assess redundant materialization and membership.
5. [PEACH-86](https://github.com/wispsy/peaches/issues/300) connects the
   advice to conditional previews under #205, with independent behavior
   checks and representative runtime and peak-memory measurements.

Use real source examples to qualify the explanations, including a reused
collection in Evok and a character-count reduction in PrettyNB. The
formatter, broad Ruff expansion and full branch or process-tree coverage
remain separate work.
