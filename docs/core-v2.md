# Wispsy Core v2

Select the candidate with `peaches lint --profile wispsy-core-v2` or
`[tool.peaches.lint] profile = "wispsy-core-v2"`. The default lint and Core v1
continue to use their existing policies. All 23 Core v2 rules default to
`error`. Python syntax and encoding diagnostics are mandatory.

| Code | Reason for admission and qualification boundary |
| --- | --- |
| B006 | Catch shared mutable defaults. Peaches also flags a mutable default annotated with a read-only interface because the annotation leaves the shared object mutable. |
| B039 | Catch mutable defaults of statically identified `contextvars.ContextVar` calls. Dynamic aliases and keyword expansion remain outside the check. |
| E722 | Catch handlers that intercept every exception. A typed handler is the passing control. Peaches also reports a bare handler that immediately re-raises. |
| F401 | Catch unused imports, including in stubs. The binding ledger records conservative treatment of dynamic namespace inspection and conditional bindings. |
| F403 | Flag wildcard imports that make names uncertain. Explicit re-exports pass. |
| F405 | Flag unresolved reads following a wildcard import. Explicitly imported reads pass. |
| F541 | Catch f-strings without replacements. Compare the Unicode fixture and the format corpus. |
| F601 | Catch repeated literal dictionary keys under Python equality. The fixture uses integer keys and the statement corpus covers equal keys of different types. |
| F602 | Catch repeated dictionary keys expressed as the same simple name. |
| F631 | Catch a nonempty tuple used as an assertion condition. |
| F632 | Catch identity comparisons with constant literals. The control uses equality. |
| F634 | Catch a nonempty tuple used as an `if` condition. |
| F811 | Catch a replacement of an unused binding. The ledger records read order, conditional definitions and dynamic boundaries. |
| F821 | Catch statically undefined names. Report conservatively when dynamic namespace operations or wildcard imports obscure resolution. |
| F822 | Catch undefined exports in statically visible `__all__` declarations. |
| F823 | Catch a local read before assignment where the binding analysis can establish it. |
| F841 | Catch unused local assignments with lexical read evidence. |
| F842 | Catch unused local annotations. Read annotations and stubs have separate binding controls. |
| F901 | Catch `raise NotImplemented` and suggest the exception class. |
| PCH001 | Catch nonblank trailing whitespace outside string content. The bounded Ruff comparison maps this to W291. |
| RUF200 | Catch invalid project TOML and metadata. Metadata validation includes local references and reports Peaches key spans. The metadata corpus records specification-driven differences from Ruff. |
| S110 | Catch silent `pass` handlers for broad exceptions. Narrow and shadowed exception types have passing controls. |
| S112 | Catch silent `continue` handlers for broad exceptions. Narrow exception types have passing controls. |

The input roster is Python source and stubs (`.py`, `.pyi`) and files named
`pyproject.toml`. Use the existing source discovery, exclusion, target version
and per-file policy settings. For a fixed consumer gate, pass `--isolated` and
name both project files explicitly alongside the Python directories. The
independent Ruff audit covers its broader rules and inputs.

`lint --json` uses schema 2 and reports suppression evidence. Exits are 0
for success, 1 for blocking findings and 2 for invocation or configuration
failure. Configured severity and suppression rules follow the existing lint
contract. Python syntax and encoding diagnostics remain blocking.

Run `python scripts/qualify_core_v2.py --ruff /path/to/ruff` from the source
checkout with the candidate distribution installed. It requires Ruff 0.17.6,
checks the exact installed roster and severity, runs a defect and a passing
control for every rule, and records both reports and exit codes. RUF200 uses
parser-native coordinates, so the comparison requires the same finding and exit
while retaining both spans. The [binding ledger](core-v2-binding-evidence.json)
and [qualification guide](qualification.md) describe the broader fixtures for
rule boundaries, metadata, discovery, suppression and stdin.

The first consumer scope is the Evok frontend, build backend, tests and both
project files. The consumer switch, candidate-versus-audit results and rollback
are tracked in [PEACH-77](https://github.com/wispsy/peaches/issues/208).
