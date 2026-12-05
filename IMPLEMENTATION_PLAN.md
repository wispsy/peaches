# Peaches implementation plan

Peaches is a Python-native library for understanding and verifying Python code. A developer should be able to define a rule as an ordinary Python function, run it against a project, and consume the same structured diagnostics from Python and CI. The first substantial use case is architectural linting for Wispsy repositories, including dependency directions, import cycles, and eventually public API boundaries.

Track scope, acceptance criteria, dependencies, and progress in the [Peaches GitHub Project](https://github.com/orgs/wispsy/projects/33). This plan records the product and architecture decisions that the issues implement.

## First release

Publish the existing checker as `peaches 0.2.0a1` under the `peaches` distribution, import, and command names. Python 3.12 is the minimum supported version. The first-party `parse-py3` library is the only runtime dependency.

- `peaches.check(paths)` and `peaches check` verify syntax and collect static import sites from Python files and directories, including `.pyi` stubs. `peaches inspect` displays import sites. These operations read and compile source for analysis without importing or executing it.
- `--json` emits the schema-1 report in UTF-8. The API and JSON report expose half-open source spans with one-based lines and zero-based UTF-8 byte columns. The CLI exits 0 for a successful check, 1 for a source diagnostic, and 2 for invalid inputs or an I/O error.
- The parser's optional target grammar uses the running interpreter's best-effort approximation. Report that mode distinctly from host compilation. Exact target compatibility requires tests under the target interpreter.
- Publish `parse-py3 0.1.0` first. Remove the source override, lock the indexed dependency, qualify the Peaches wheel and sdist in clean environments on the existing Linux, macOS, and Windows matrix, and check distribution metadata. Publish with Trusted Publishing and verify a fresh indexed install, both artifact records, and the CLI and library entry points.

## Architecture

| Responsibility | Contract |
| --- | --- |
| Source and syntax | `parse-py3` owns encoding, source coordinates, tokens, native ASTs, compile diagnostics, and static import sites. Peaches owns project discovery, configuration, and orchestration. |
| Shared analysis | Peaches computes only the analyses selected rules request, once per file or project per run. Start with file syntax and tokens, then lexical scopes and import graphs. Represent unresolved facts explicitly. Expose read-only query interfaces as their semantics stabilize. |
| Rule evaluation | Rules are explicitly registered Python callables with stable IDs, severity defaults, and declared analysis requirements. Importing a registered rule runs trusted Python code. Keep rule loading explicit and leave target source as data. |
| Diagnostics | Use a common record for rule ID, severity, message, source span, explanation, evidence, related locations, and optional edits. Report syntax errors, target-version incompatibility, correctness findings, and style findings as distinct categories. Publish a versioned JSON schema and examples before consumers depend on new fields. |
| Source edits | Use token-aware spans against original source and validate applies through the same analysis layer. Preview edits as deterministic diffs. Reject stale or overlapping edits, preserve encoding and newline conventions, and compile and recheck before writing. Make unsafe changes opt-in. |
| Consumers | The Python API owns behavior. CLI, JSON, and future editor and terminal adapters consume the same reports. Dynamic test execution would have an explicit entry point and its own execution model. |

Keep the core pure Python with a small first-party dependency surface. Evok owns environment and interpreter selection. Astree can consume or expose structural views where that reduces duplicate work. Carets and Escape Colors belong in optional presentation adapters. Keep Hidden Moves, Enforce Type, and other ecosystem integrations opt-in and driven by a concrete consumer.

## Delivery order

| Checkpoint | Work | Exit criteria |
| --- | --- | --- |
| Installable syntax alpha | [PEACH-04](https://github.com/wispsy/peaches/issues/7) roadmap, [PY3-02](https://github.com/wispsy/parse-py3/issues/3) parser release, [PEACH-05](https://github.com/wispsy/peaches/issues/8) checker release | Wheel and sdist resolve from PyPI; fresh installs reproduce the documented library and CLI behavior. |
| Static analysis foundation | [PEACH-06](https://github.com/wispsy/peaches/issues/9) source selection and target grammar, [PEACH-07](https://github.com/wispsy/peaches/issues/10) diagnostic contract, [PEACH-08](https://github.com/wispsy/peaches/issues/11) shared file analysis | Stable discovery with explicit configuration precedence, tested source spans and report fixtures, and parse-once behavior for multiple consumers. |
| Programmable linting | [PEACH-09](https://github.com/wispsy/peaches/issues/12) public rule API, [PEACH-10](https://github.com/wispsy/peaches/issues/13) curated initial rules | A separately packaged rule can be explicitly enabled and returns the same ordered diagnostics in Python and JSON. Fixtures cover rule selection, diagnostic locations, and rule failures. |
| Project and architecture analysis | [PEACH-11](https://github.com/wispsy/peaches/issues/14) import graph, [PEACH-12](https://github.com/wispsy/peaches/issues/15) architecture policies | Source roots and relative imports resolve deterministically. Fixtures distinguish local, external, and unresolved edges. A Wispsy repository can run a configured dependency policy and inspect evidence for violations and cycles. |
| Edits and adoption | [PEACH-13](https://github.com/wispsy/peaches/issues/16) safe fix previews and apply, [PEACH-14](https://github.com/wispsy/peaches/issues/17) compatibility and editor adoption | Authorized safe edits are minimal, validated, and idempotent. Compatibility claims come from differential fixtures. Performance and editor work follow measured use. |

PEACH-06 and PEACH-07 can proceed independently after the alpha gate. PEACH-08 uses their contracts. A dependency policy should land before adding broader semantic inference. Start with a small rule set and document any overlapping Ruff codes only when meaning, location, and behavior have been checked. Keep the existing static `check` behavior during the alpha series and introduce `lint` when the rule API is usable.

## Verification and later scope

- Use focused fixtures for encodings, newline variants, syntax and compile-only errors, import aliases, relative and conditional imports, and source that would have visible side effects if executed.
- Check project discovery on the supported operating systems, including overlapping roots, symlinks, ordering, and file exclusions. Pin report examples so JSON coordinates and exit behavior stay predictable.
- Use a representative Wispsy repository as the architectural linting pilot. Start with explained, advisory findings and promote a policy to required CI after its false positives have been reviewed.
- Defer formatter parity, full type checking, test and coverage execution, notebook support, LSP integration, caching, and native acceleration until the rule and project analysis APIs have real consumers. Benchmark cold and incremental runs before choosing a cache or accelerator.
