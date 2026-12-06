# Python rules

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
or `scope`). Source, line and position queries are always available. A
rule receives the declared facts for each valid file and returns an
iterable of findings. Files with syntax, encoding or compile errors retain
their compiler diagnostics. Findings are sorted by position and identifier
in the shared report. Evaluation errors identify the rule and file and
raise `RuleError` in Python or exit 2 on the CLI.

## Built-in rules

`peaches lint src` runs the built-in collection. Repeating `--rule`
selects only the named built-ins or trusted package rules. The Python
equivalent of the default CLI selection is `lint("src", rules=BUILTIN_RULES)`.

| Rule | Finding | Example |
| --- | --- | --- |
| `PCH001` | Trailing spaces or tabs on a nonblank line, outside string literals. | `value = 1` followed by spaces |
| `PCH101` | A `global` declaration in a function scope, including nested functions. | `def reset(): global state; state = None` |

`PCH001` overlaps Ruff `W291` on ordinary lines. Unlike Ruff `W291`,
Peaches skips trailing whitespace that is part of a multiline string.
Blank-only lines are outside `PCH001` and correspond to Ruff `W293`.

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
without changing the AST. Every candidate is reparsed and compiled, and
selected rules can neither introduce new findings nor propose another round
of eligible edits. Explicit edit batches are rechecked against the rules the
caller supplies.

All files are validated before the command writes. Each file is replaced
atomically after Peaches confirms that the on-disk bytes still match the
preview. A write failure can leave earlier files in the batch applied.
