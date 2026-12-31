# Python rules

## Wispsy Core v1

Choose the versioned profile with `peaches lint --profile wispsy-core-v1`
or set `profile = "wispsy-core-v1"` in `[tool.peaches.lint]`. The profile
checks decoding, parsing, host compilation, and these independently
qualified diagnostics within their documented scope.

| Rule | Scope |
| --- | --- |
| F401 | Unused imports with an unambiguous lexical binding and no recognized dynamic lookup |
| F403 | Wildcard imports |
| F811 | Repeated unused imports and supported function, class, and assignment replacements |
| F821 | Undefined names with a resolved module lookup and no wildcard or recognized dynamic lookup |
| F822 | Missing exports in one literal module-level `__all__` assignment without recognized dynamic exports |
| F823 | Definitely unbound local reads with an earlier module binding of the same name |
| F841 | Single unused local assignments in supported function bodies |
| PCH001 | Trailing whitespace on nonblank lines outside string literals, comparable to the corresponding W291 subset |

Use `peaches rules --profile wispsy-core-v1 --rule E731` for the JSON
inventory. It identifies experimental and advisory rules, reports requested
unsupported IDs, and shows effective enablement and severity. Supply
`--path` to include per-file ignores. Explicit configuration supports
`ignore`, `per-file-ignores`, and `severity` for profile members.
Profile rule selection is fixed. Unsupported rule requests, unknown lint
settings, and empty source selections exit 2. Actionable findings exit 1.

The profile uses Peaches source roots and exclusions, plus explicit input
paths. Inline Peaches directives and line-level `noqa` apply as documented
below. Schema-2 reports list inline-suppressed diagnostics under
`suppressed` on affected files. Ruff file-level directives, ignore-file
discovery, other Ruff selectors, and full rule parity are residual Ruff
policy.

## Opt-in async checks

Select the async family with `select = ["ASYNC"]` in `[tool.peaches.lint]`.
To enable an individual diagnostic on the CLI, use `peaches lint --rule ASYNC251`.

| Rule | Scope |
| --- | --- |
| ASYNC100 | Resolved Trio and AnyIO cancellation scopes with no checkpoint, plus `asyncio.timeout` and `timeout_at` for Python 3.11 and newer |
| ASYNC105 | Discarded calls to Trio `sleep`, `sleep_forever`, and the three `trio.lowlevel` checkpoint functions |
| ASYNC115 | Trio and AnyIO sleeps with a literal zero delay |
| ASYNC116 | Trio and AnyIO sleeps with a finite literal delay greater than 24 hours |
| ASYNC210 | Direct blocking HTTP calls to `urllib.request.urlopen`, `urllib3.request`, and module-level `requests` and `httpx` request functions |
| ASYNC220 | Direct `subprocess.Popen` or `os.popen` calls |
| ASYNC221 | Direct synchronous process calls such as `subprocess.run` and `os.system` |
| ASYNC222 | Direct `os.wait`, `wait3`, `wait4`, `waitid`, and `waitpid` calls |
| ASYNC230 | Direct `open`, `io.open`, and `pathlib.Path(...).open` calls |
| ASYNC251 | Direct `time.sleep` calls |

The checks require a resolved call in an asynchronous function's execution
context. They include eagerly evaluated defaults and comprehensions. Analysis
stops at deferred generator and synchronous callback bodies, and excludes
calls in annotations. Import aliases can resolve to supported APIs. Conditional
bindings, shadowed names, and unknown receivers stay outside the checks.
ASYNC105 leaves assigned, returned, passed, and awaited coroutines to the
caller. These rules emit diagnostics without edits.
Process methods on instance receivers and mode-dependent `os.spawn*` calls
remain outside the process rules. ASYNC222 skips waits whose flags explicitly
include `os.WNOHANG`, including imported aliases and bitwise flag combinations.

ASYNC100 treats an `await`, `yield`, async iteration, or a nested async
context manager as a possible checkpoint. Defaults and other eager expressions
are checked in their enclosing frame. A checkpoint in a deferred function
body does not count toward its enclosing scope. Use `--target-version 3.10`
to exclude the Python 3.11 `asyncio` timeout APIs. ASYNC115 and ASYNC116
analyze a single positional delay or `delay=` and leave dynamic values
and argument unpacking alone.

## Opt-in import sorting

`peaches lint --rule I001` checks import ordering and blank-line separation
in module-level import blocks in Python source and stubs. It distinguishes
future, standard library, third-party, first-party, and relative imports.
First-party classification looks for modules, stubs, and package directories,
including namespace packages, under the configured Peaches source roots.
Standard library names come from the interpreter running Peaches.

The rule checks the body of top-level guards that resolve to
`typing.TYPE_CHECKING`. Runtime guards and nested functions stay outside its
scope. Standalone comments immediately above imports travel with those lines
when checking group spacing. Inline comments, wildcard imports, and statements
sharing a line act as boundaries. The rule recognizes `isort: off`, `on`,
`skip`, `split`, and `skip_file`. Use these directives or per-file ignores for
intentional import order. The rule offers no fixes.
`scripts/qualify_ruff_core.py --import-sorting-evidence` records the bounded
comparison with Ruff 0.17.6.

## Opt-in security checks

Select `S` in lint configuration or request an individual code with
`peaches lint --rule S102`. The checks emit diagnostics without edits.

| Rule | Scope |
| --- | --- |
| S102 | Calls to the built-in `exec`, including statically resolved imports and aliases |
| S110 | Broad exception handlers containing only `pass` |
| S112 | Broad exception handlers containing only `continue` |

S102 uses lexical bindings. A shadowed name, a reference that does not call
`exec`, a conditional alias, and a wildcard-import namespace stay outside its
scope. The check does not infer where executed source comes from. The
`--security-evidence` qualification records locations and exit status alongside
Ruff 0.17.6 for all three rules.

## Opt-in Bugbear checks

Select `B` in the lint configuration or request an individual code with
`peaches lint --rule B023`. The checks emit diagnostics without edits.

| Rule | Scope |
| --- | --- |
| B006 | Mutable argument defaults, including supported collection constructors |
| B009 | Resolved `getattr` with exactly two positional arguments and a constant attribute identifier |
| B010 | Resolved `setattr` with exactly three positional arguments and a constant attribute identifier |
| B013 | A one-element exception tuple with a regular, non-starred item |
| B014 | Repeated names in an exception tuple made entirely of bare names |
| B023 | A directly nested function or lambda reads a `for` or `async for` target from an enclosing scope |
| B029 | An empty tuple in an `except` or `except*` handler |
| B039 | Mutable defaults passed to a resolved `ContextVar` constructor |

The attribute checks leave dynamic names, argument unpacking, private-name
mangling, and names that Python would normalize outside their scope. B023
uses lexical binding identity to distinguish an enclosing loop target from a
locally bound argument or assignment. It checks direct reads inside callbacks
defined in the loop body, including tuple and starred targets. It skips loop
`else` suites, nested comprehension reads, deeper functions, and immediately
invoked nongenerator lambdas. It does not infer when a named function is called.

The exception-tuple rules check both `except` and `except*`. B014 leaves
attribute lookups, calls, unpacking, and alias equivalence outside the check.
The Ruff differential records the narrower treatment of dynamic exceptions.

## Opt-in simplification checks

Select `SIM` in the lint configuration or request an individual code with
`peaches lint --rule SIM103`. The checks emit diagnostics without edits.

| Rule | Scope |
| --- | --- |
| SIM101 | Adjacent resolved `isinstance` calls in an `or` expression that check the same name with name-based type arguments |
| SIM102 | An `if` whose sole statement is another `if`, with no `else` or `elif` on either |
| SIM103 | A single boolean literal return in an `if` and the opposite boolean literal in its `else` or immediately following in the same suite |
| SIM208 | Double negation in a direct truth test, such as an `if` condition or a match guard |
| SIM210 | `True if test else False`, which coerces the test to a boolean |
| SIM211 | `False if test else True`, which negates the test |

SIM101 skips calls, attributes, and other expressions as subjects or type
arguments. It leaves nonadjacent checks alone to preserve their evaluation
order. SIM103 distinguishes booleans from integers and does not combine
branches with intervening statements.

SIM208 leaves value-producing expressions such as `flag = not not value`
alone because the negations produce a `bool`. SIM210 and SIM211 require
literal `True` and `False`, including in stub files.

## Custom rules

A rule is an ordinary Python callable registered in a `Rule` record. A
separate package can export rules as module attributes.

```python
# example_checks/rules.py
from peaches import Finding, Rule

def require_no_global(context):
    for scope in context.scope.children:
        for declaration in scope.declarations:
            if declaration.kind == "global":
                yield Finding(declaration.span, "Avoid shared global state")

no_global = Rule("TEAM001", require_no_global, requires={"scope"})
```

Pass selected rules to `lint("src", rules=[no_global])` or run
`peaches lint src --rule example_checks.rules:no_global --json`.
The CLI emits schema 2 by default when lint output is JSON. Install rule
packages in the same environment as Peaches. Importing a rule runs trusted
package code. Peaches reads, parses, and compiles target files without
executing them.

A rule identifier begins with an uppercase letter and includes a digit.
Use a project-specific prefix and reject duplicate identifiers in a
selection. A rule declares its default severity (`error`, `warning`,
or `info`), category, and the inputs it uses (`tree`, `tokens`, `imports`,
`scope`, `bindings`, or `import_execution`). Source, line and position queries are always available. A
rule receives the declared facts for each valid file and returns an
iterable of findings. Files with syntax, encoding or compile errors retain
their compiler diagnostics. Findings are sorted by position and identifier
in the shared report. Evaluation errors identify the rule and file and
raise `RuleError` in Python or exit 2 on the CLI.

## Function-local binding availability

Rules and advisories can request `requires={"binding_availability"}`.
Each fact links a read to its lexical reference, an availability status,
and the possible declarations that reach it. Statuses distinguish
`bound`, `possibly-bound`, `unbound`, `unresolved`, and
`indeterminate`. The analysis models local assignments and deletion,
branch merges, possible loop iterations, returns, and exception suites.
In `if` conditions, assignment expressions in Boolean chains propagate
their bindings along the paths that evaluate them, including short-circuit
branches and `not`. Other expression forms containing assignments can
still produce indeterminate facts.
In supported loops, `continue` feeds the next iteration and `break`
reaches the following statement without executing the loop's `else`.
Ordinary `try` suites carry these transfers through `finally`. Exception
handler aliases are cleared before either transfer. Receivers and indices
inside an unpacking target see names stored by earlier elements.
Context managers evaluate items and store targets in order. Reads after
the suite include paths where a manager may have suppressed an exception
during a later entry, a compound target store, or the body.
Match cases track sequence, mapping, class, and OR-pattern captures. A
successful case passes its captures to the guard and body. Failed guards
can leave captures in scope, and failed destructuring conservatively keeps
possible captures from the attempted pattern. A successful OR pattern
joins the definition sites from its possible alternatives.
It retains uncertainty for dynamic namespace access, unsupported
compound statements, transfers through cleanup, and reads through
unresolved or nonlocal scopes.

## Import execution

Rules and advisories can request `requires={"import_execution"}` to read
`context.import_execution`. Each record locates a static import or a
recognized dynamic import call and identifies its enclosing module, class
and function scopes. Records distinguish re-exports, wildcards, future
statements, exception handlers, and imports guarded by a lexically
resolved `typing.TYPE_CHECKING` flag. The import-error flag identifies
the surrounding handler syntax. Dynamic import targets and unresolved
bindings remain uncertain.

## Python binding facts

Rules that declare `requires={"bindings"}` get a shared `BindingIndex` for
each valid file. `scopes` lists the module and nested functions, classes,
lambdas, and comprehensions. Scope IDs index this tuple and each nested
scope records its parent. `declarations` lists source sites in order,
and `bindings` groups sites by lexical owner and name. A site's `scope`
describes where it occurs. Its `owner` can differ for a `global` or
`nonlocal` write, or for a walrus assignment inside a comprehension.
Directives themselves appear in `declarations`. They create no value and
are omitted from binding groups.

Spans use the usual half-open UTF-8 byte coordinates and mark the relevant
syntax site, such as a parameter, import alias, or definition. Assignment,
deletion, annotation, and exception sites record lexical ownership. They
provide no guarantee that a value exists at runtime. An owner of `None`
marks an unsupported binding, such as a wildcard import, type parameter,
or class-private name that requires mangling. Expressions in annotations
and type alias values are outside the index.

`references` lists source name reads, including the read side of augmented
assignment. Each immutable `Reference` records its spelling, span, occurrence
scope, and lexical lookup owner. A module owner includes ordinary global or
built-in lookup, even if the file declares no matching binding. An owner of
`None` marks a lookup this model leaves unresolved, including implicit class
namespace reads, mangled names, and generic type-parameter reads. Use the
owner and spelling together to find matching declaration sites. These facts
describe lexical lookup. Establishing which definition can reach a read
requires control-flow analysis.

Qualification compares source declarations with CPython's `symtable` for
class and function bindings, explicit globals and nonlocals, private names,
comprehensions, and generic definitions. Peaches reports a lexical scope for
an inlined comprehension. CPython may represent its symbols in the enclosing
table. Compiler-created temporaries and generic annotation scopes are outside
the public binding index.

## Built-in rules

`peaches lint src` and `lint("src")` run the built-in collection by default.
Configure a project's default selection and severity in its Peaches settings.

The opt-in correctness rules use Peaches' binding and reference index:

```toml
[tool.peaches.lint]
select = ["F401", "F811", "F821", "F841"]
```

The initial profile detects unused imports, duplicate unused imports, missing
global names, and unused simple local assignments. It recognizes explicit
import re-exports, static `__all__` entries, annotation name usage, and same-line
`noqa` for these four codes. Standalone `# ruff: noqa` and `# flake8: noqa`
comments suppress overlapping Ruff rules throughout a file. Include rule codes,
as in `# ruff: noqa: F401, F821`, to limit the suppression. Diagnostics
contain no automatic edits.

Select `F402` to flag loop targets that replace earlier imports in lexical scope.
It covers explicit loops, including unpacking and async loops. For a
conditional import it compares bindings in the same structural region,
including the success path of a try statement. Nested or separate conditional
regions do not by themselves establish that the import reaches a loop.
Explicit global or nonlocal bindings can shadow an import made in the same
scope. Private names follow the surrounding class's mangling context.

Select `F404`, `F406` and `F407` to check the future-import preamble,
wildcard imports outside module scope, and unknown future features. These
rules may inspect the parsed tree after CPython rejects the module. A
suppression applies to its lint finding and leaves the syntax diagnostic
visible. These lint rules treat relative imports from a package's
`__future__` module as ordinary imports. Host compiler validation applies
independently. For a continued wildcard import, the closing physical line
can carry `noqa: F406`. Rules that request `parsed_tree` may also request `tokens`.

Select `F405` explicitly to flag unresolved names read after an unconditional
module-level wildcard import. It reports possible wildcard-provided names and
honors both line and file suppressions.

Select `F501`–`F509` to check literal percent formats and statically known
substitutions. The rules track mapping keys, tuple arity, star width and
precision, and conversion characters. Dynamic operands and starred tuple
expansions can leave substitution counts unknown. Bytes formats are outside
this rule set. A mapping supplied to a format with no conversions is allowed.

Select `F521`–`F525` to check literal `str.format` calls. The rules inspect
nested replacement fields, follow automatic numbering, and compare the root
of each placeholder with the positional and keyword arguments. Positional
indices before a starred argument remain known. Unknown expansions leave
some checks inconclusive. Mixed numbering reports F525 before argument counts.

Select `F621` and `F622` to check extended unpacking targets against
CPython's operand limits and one-star-per-target rule. Each nested target
has its own limit. Required compiler diagnostics still apply when the
corresponding lint finding is suppressed.

Select `F633` to flag the obsolete `print >> stream` syntax when the
left operand resolves to the built-in print function, including explicit
imports and aliases. Shadowed or uncertain bindings are skipped.

Select `F701`, `F702`, `F704`, `F706`, and `F707` for invalid control
transfers and misplaced bare exception handlers. Loop bodies admit break
and continue, and function bodies admit return and yield. Nested functions
and classes establish their own boundaries. Loop `else` suites use the
enclosing scope.

Select `RUF200` to lint TOML syntax in named `pyproject.toml` files.
Discovery includes these files only when a project file rule is selected.
Severity and path-based ignores apply. Peaches checks project identity and
dynamic fields, build requirements, dependencies and groups, entry points,
readme and contact declarations, SPDX expressions and license glob syntax.
Metadata findings highlight the affected key in UTF-8 coordinates. Missing
keys point to their containing table.
Use `# peaches: ignore[RUF200]` on the highlighted key's line to record a
suppressed metadata finding in schema 2. Syntax and encoding findings remain
visible.
Readme and legacy license files, license glob matches, and backend directories
are checked relative to the project that declares them. References must resolve
inside that project. License text uses UTF-8 and README text uses UTF-8 or its
declared charset. Backend-generated metadata remains outside the check.
[Pyproject specification](https://packaging.python.org/en/latest/specifications/pyproject-toml/)

License expressions use the SPDX 3.27.0 license and exception identifiers,
including deprecated IDs, plus local SPDX `LicenseRef-` identifiers. Peaches
normalizes casing for listed identifiers and operators and preserves the
spelling of the custom reference suffix. See the
[Python license-expression specification](https://packaging.python.org/en/latest/specifications/license-expression/).

Peaches maintains the identifier snapshot in `src/peaches/_spdx_identifiers.py`.
To update it, extract and sort `licenseId` and `licenseExceptionId` from the
same tagged upstream `licenses.json` and `exceptions.json`, retaining deprecated
entries. Check for case-insensitive duplicates and compare the result with
the Packaging release using that list. Run `scripts/qualify_spdx.py` and the
project TOML tests against the installed wheel and sdist before updating
the pinned version. [SPDX upstream data](https://github.com/spdx/license-list-data/tree/v3.27.0/json)

```sh
peaches lint --rule RUF200 .
```

Project lint uses [parse-toml](https://github.com/wispsy/parse-toml) on every
supported Python host. The parser preserves original locations and enforces
the same resource limits across hosts.
Lint findings use normal Peaches reports and preserve the active config
error exit. To lint a broken `pyproject.toml` that would otherwise be
the active configuration, select another valid TOML config with
`--config`. Python-only commands retain Python file discovery.

Select `F842` to flag unused function-local annotations without values. A
name that also has a value binding, a resolved read, or a possible use from
an unresolved reference is outside this rule's scope.

Select `E703` to report unnecessary trailing semicolons. `E702` reports
semicolons that separate two statements.
Select `E722` to report exception handlers that omit the exception type.
The diagnostic highlights the `except` keyword.
Select `F631` and `F634` to report tuple literals with elements in an
`assert`, `if`, or `elif` test. Check whether a comma created an unintended
tuple.
Select `F632` to flag identity comparisons with constant literals and
newly constructed list, set, or dictionary expressions. Use `is` or `is not`
to test whether a variable is a singleton such as `None`.
Select `F901` to flag raises of an unqualified `NotImplemented` name or call.
Use `NotImplementedError` for an unimplemented operation that needs to raise.
Select `F601` to flag repeated hashable literal keys in a dictionary,
including equal values such as `True` and `1`. Select `F602` to flag
repeated bare-name keys within a dictionary literal.
Select `F541` to flag f-strings without replacement fields. Adjacent string
literals that form one f-string expression share its replacement fields.
Conditional definitions, dynamic namespaces, and uncertain class lookup
receive conservative treatment. Reaching definitions, full import redefinition
coverage, formatting, and the broader Ruff profile remain separate gates.

```toml
[tool.peaches.lint]
select = ["PCH001", "PCH101"]

[tool.peaches.lint.severity]
PCH101 = "warning"
```

`select` accepts exact built-in rule IDs or whole families such as `F`.
An empty list leaves syntax
verification enabled. Repeating `--rule` or supplying `rules=` in Python
replaces the default selection. Severity overrides apply to selected rules,
including explicitly loaded package rules. Warning and info findings appear
in reports and only errors affect lint's exit status. `lint` and `fix`
share this configuration. An exact code severity overrides its family.

Lint and rule inventory use the closest `pyproject.toml` from the working
directory upward unless `--config` chooses a file or `lint --isolated`
skips configuration. Use `extend` to load lint settings from a parent TOML
file relative to the declaring file. Child keys replace inherited keys.
`per-file-select` replaces the selected rules for matching files and
`per-file-target-version` chooses their parser targets. Exact paths win,
followed by globs with more literal characters and then descending lexical
order. Explicit `--rule` and `--target-version` take precedence over their
respective per-file settings.

| Rule | Finding | Example |
| --- | --- | --- |
| `PCH001` | Trailing spaces or tabs on a nonblank line, outside string literals. | `value = 1` followed by spaces |
| `PCH101` | A `global` declaration in a function scope, including nested functions. | `def reset(): global state; state = None` |

`PCH001` overlaps Ruff `W291` on ordinary lines. Unlike Ruff `W291`,
Peaches skips trailing whitespace that is part of a multiline string.
Blank-only lines are outside `PCH001` and correspond to Ruff `W293`.

## Suppress findings

```toml
[tool.peaches.lint]
ignore = ["PCH101"]

[tool.peaches.lint.per-file-ignores]
"legacy.py" = ["PCH001"]
"generated/*" = ["PCH001"]
```

Project and file ignores apply after rule selection, including explicit
`--rule` and `rules=` selections. File patterns match case-sensitively against
the resolved, slash-separated path relative to the configuration directory.
`*` can cross directory separators. Matching patterns combine their ignored
IDs. Files outside the configuration directory are outside these patterns.

On a particular line, use a Python comment such as
`# peaches: ignore[PCH001, PCH101]`. It suppresses the named findings whose
span starts on that line. A directive inside a string has no effect.

Set `unused-suppressions = "warning"` in the lint table to report `PCH002`
for enabled rule codes in unused Python directives. Inline directives have
priority over file-wide directives. A blanket `noqa` counts as used if it
suppresses any finding. `"error"` and `"info"` are also accepted severities.

These settings apply to rule findings from lint. Syntax, encoding, and
compatibility errors remain visible. Rule-driven fixes skip suppressed
findings and preserve active inline directives when validating a candidate.
A directive keeps its source line through the opening `#` and its rule IDs.
The intact line can shift when earlier text changes, and trailing whitespace
can still be cleaned up.

## Preview and apply edits

Run `peaches fix src` to preview a unified diff and
`peaches fix src --apply` to write the validated changes. Both commands
accept the same rule selection as `lint`. Add `--unsafe` to include
proposals classified as unsafe. The Python API offers `preview_fixes`
for rule output and `plan_edits` for explicitly supplied `SourceEdit`
records. Call `apply()` on a plan to write it.

Peaches checks spans and expected text, rejects overlapping edits, preserves
the original file encoding, and uses the original line endings for
replacement text. Safe edits may replace whole tokens or edit trivia
without changing the AST. A mixed batch must pass that check with only its
safe edits applied to the original. Peaches then reparses and compiles the
complete candidate and rechecks the selected rules.

An existing finding can survive at its mapped UTF-8 span with the same code,
message, and severity. An identical finding at a different source site counts
as new. If an endpoint lands inside replaced text, Peaches cannot establish the
mapping. This check uses source coordinates within one edit plan. Rule-driven
fixes must also be idempotent. Explicit edit batches are rechecked against
the rules the caller supplies.

All files are validated before the command writes. Each file is replaced
atomically after Peaches confirms that the on-disk bytes still match the
preview. A write failure can leave earlier files in the batch applied.


## Edit qualification

`scripts/qualify_edits.py` checks the installed edit API against Python's
compiler and tokenizer and compares the resulting bytes with explicit
expectations. The fixture covers BOM, Latin-1, mixed newlines and missing
final newlines, plus stale revisions, overlapping edits, unsafe opt-in,
suppression anchoring, and an idempotent replay.

## Opt-in modernization and stub checks

UP017 reports resolved `datetime.timezone.utc` uses for Python 3.11 and
newer, where `datetime.UTC` is available. UP019 reports resolved
`typing.Text` and `typing_extensions.Text` references, including unquoted
annotations in supported lexical scopes. Quoted and ambiguous annotations
stay outside the check.

PYI001 checks public module-level names assigned to known `TypeVar`,
`ParamSpec`, and `TypeVarTuple` factories in stubs. Select it per file or
family when applying stub naming conventions. The checks emit diagnostics
without edits. Run `scripts/qualify_ruff_core.py --modernization-evidence`
for the Python target, alias, shadowing, and stub controls.
