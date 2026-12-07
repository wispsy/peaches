# Reasoning and advice

An `Assessment` describes an observed source construct and the consequences
and alternatives that follow from the available evidence. An observation
has a source span. Evidence can identify additional source sites or describe
a measurement supplied by the caller. The certainty of each claim applies
to that claim alone.

| Certainty | Meaning |
| --- | --- |
| `established` | Supported by observed source or language semantics. |
| `inferred` | Derived from evidence, with assumptions listed where needed. |
| `measured` | Supported by an observation made during execution or benchmarking. |
| `unknown` | The available evidence cannot establish the claim. |

Evidence, assumptions, and alternatives have IDs local to an assessment.
Claims refer to their evidence and assumptions by ID. An alternative records
advantages, disadvantages, preconditions, risks, and optional source edits.
A recommendation identifies an alternative and names the conditions under
which to consider it. Its conditions must include the alternative's
preconditions. Source spans use half-open UTF-8 byte coordinates.

These records are available from `peaches` for callers that produce their
own assessments. For example, a caller with a source span for a list
comprehension can record an observation and a separate claim about storage.

```python
from peaches import Assessment, Assumption, Certainty, Claim, Evidence, Observation


def eager_list(span):
    return Assessment(
        "EXAMPLE001",
        Observation("The expression constructs a list.", span),
        evidence=(Evidence("comprehension", "The expression is a list comprehension.", span),),
        assumptions=(Assumption("input-grows", "The number of produced items grows."),),
        consequences=(Claim(
            "The list stores a reference for each produced item.",
            Certainty.INFERRED,
            evidence=("comprehension",),
            assumptions=("input-grows",),
        ),),
    )
```

## Eager list construction in a loop

`peaches.advise(paths)` reports `PCH201` when a synchronous `for` loop
uses a list comprehension directly as its iterable.

```python
for record in [parse(line) for line in lines]:
    process(record)
```

The list is built before the body runs. A generator could produce records
on demand and reduce the memory needed for the list. Review how calls to
`parse` and `process` interact, when exceptions must surface, and whether
an early exit may skip later calls. Speed and peak memory on a particular
workload require measurement. The assessment includes keeping the list
comprehension as an alternative and offers no source edit.

When the source contains a `break` targeting the loop or a `return` in its
body, the recommendation describes when to keep eager evaluation. A `raise`
can interrupt iteration if it propagates. The advisory also points to producer
calls, a lexical binding read by the first iterable and the body, and `append` or `add` calls
that mention the loop target. These source sites help guide review of effects,
binding, and retention. A nested comprehension can bind the same spelling
independently. A single comprehension clause over an unstarred tuple
literal gives a static upper bound on the number of items produced.

```python
from peaches import advise

report = advise("src")
for file in report.files:
    for assessment in file.assessments:
        print(file.path, assessment.code, assessment.recommendation)
```

The advisory covers direct iteration and a function-local list comprehension
assignment followed immediately by one or more loops over that binding.
It uses lexical references to distinguish a single traversal site from
repeated traversals and other reads, such as a return that can retain the
list. With no other observed use, considering a generator still assumes
that the collection is consumed once and that evaluation order is safe.
Expressions containing async comprehensions or `await` are skipped.
`advise` uses the
common source selection and target grammar, and tracks syntax and
compilation errors in `report.files`. `report.passed` reflects these
errors. Reporting advice does not change the results of `lint` or `fix`.

Run `peaches advise src` for readable evidence, trade-offs, and conditions.
Use `peaches advise src --json` for the [advice report](reports.md#advice-reports).
The command exits successfully when it reports only advice.

## Register a Python advisory

Pass trusted `Advisory` instances to `advise(..., advisories=...)` to select
evaluators explicitly. The default selection is `BUILTIN_ADVISORIES`. An
empty selection still reports syntax and compilation errors. Evaluators
run only for valid source and must return `Assessment` objects with the
registered code. Reports order results by source location, then code.
Evaluator errors raise `AdvisoryError` with the code and file path.

```python
import ast

from peaches import BUILTIN_ADVISORIES, Advisory, Assessment, Observation, advise


def inspect_assertions(context):
    for node in ast.walk(context.tree):
        if isinstance(node, ast.Assert):
            yield Assessment(
                "EXAMPLE001",
                Observation("Optimized Python omits this assertion.", context.span(node)),
            )


assertions = Advisory("EXAMPLE001", inspect_assertions, requires=frozenset({"tree"}))
report = advise("src", advisories=[*BUILTIN_ADVISORIES, assertions])
```

`AdvisoryContext` uses the same declared analyses as `RuleContext` (`tree`,
`tokens`, `imports`, `scope`, and `bindings`). Each public `tree` access
returns an isolated snapshot. Immutable facts such as bindings can be
shared by evaluators in the same run.
