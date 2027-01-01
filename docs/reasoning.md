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
can interrupt iteration if it propagates. The advisory points separately to
calls in the first iterable expression, calls involved in item production,
and calls in the body. The first iterable expression can run before
iteration with either form. A later producer call can run after earlier
loop iterations if the comprehension becomes a generator. The call sites
support conditional claims about ordering and exceptions. Lambda bodies and
nested generator bodies are deferred, while lambda defaults and the first
iterable of a nested generator are evaluated when that expression runs.

The advisory points to lexical bindings shared by the first iterable and
the body. When item production reads a resolved binding and the body writes
or deletes an attribute or item through that binding, it highlights both
sites. It follows loop items through simple local copies and tuple literals
when each name read has a unique reaching definition. It reports attribute
or item stores, call arguments, returns, and yields that can carry the item.
Fresh list literals at these sites can carry items, including when nested
inside tuples. The same applies to values of fresh dictionaries with
distinct constant keys. Mutable containers assigned to names require
separate mutation analysis.
A default argument can capture an item when a callable is created. A
closure body can read the same cell after the loop assigns a later value.
PCH201 identifies the call and source of each fact for a direct zero-argument
call inside the loop or in the statement immediately after it. It follows
inline lambdas and uniquely resolved local definitions or lambda assignments.
For a direct return or yield that can expose a closure, it also identifies the
escape site.

When a supported call in the loop can write or delete through a lexical
binding used by item production, the advisory points to the call, the write,
and the producer read. Subsequent production can observe the changed state
under lazy evaluation. Decorated, asynchronous, generator and ambiguous
callees stay opaque. Indirect references to a named callable, including
exposures and attribute access, prevent invocation analysis. Calls with
explicit arguments remain outside this analysis. An explicit write is evidence
of a possible effect. Other calls, operators and runtime behavior can still
matter.

The advisory also points to deferred reads in nested closures that resolve to
the loop target or a local copy. A nested comprehension can bind the same
spelling independently. A single comprehension clause over an unstarred
tuple literal gives a static upper bound on the number of items produced.

```python
from peaches import advise

report = advise("src")
for file in report.files:
    for assessment in file.assessments:
        print(file.path, assessment.code, assessment.recommendation)
```

The advisory covers direct iteration and a function-local list comprehension
assignment, optional adjacent copies to local names, and one or more
loops over those names. Each recognized copy and traversal needs a unique
reaching definition. The advisory distinguishes one traversal site from
repeated sites. It points out a recognized list method call or indexed
write, and direct returns or arguments that allow the list to escape.
It reports other reads separately when their effects are unresolved. With no other observed use, considering a generator still assumes
that the collection is consumed once and that evaluation order is safe.
Expressions containing async comprehensions or `await` are skipped.
`advise` uses the
common source selection and target grammar, and tracks syntax and
compilation errors in `report.files`. `report.passed` reflects these
errors. Reporting advice does not change the results of `lint` or `fix`.

Run `peaches advise src` for readable evidence, trade-offs, and conditions.
Use `peaches advise src --json` for the [advice report](reports.md#advice-reports).
The command exits successfully when it reports only advice.

## Python compatibility and modernization

`peaches advise src --config pyproject.toml` reads the selected project's
`[project].requires-python`. The same checks run in the advice stage of
`peaches verify` when `[tool.peaches.verify]` sets `advice = true`.

| Code | Evidence |
| --- | --- |
| `PCH202` | The host can parse the file, and its approximation of the project's minimum grammar rejects it. |
| `PCH203` | A direct module-level import or a lexically unshadowed qualified use names a catalogued standard-library API introduced after the floor. |
| `PCH204` | The floor permits a modern spelling for selected `typing` aliases, a standard-library spelling for selected `typing_extensions` imports, or `tomllib` in place of `tomli`. |
| `PCH205` | An installed release that matches a direct unconditional requirement has `Requires-Python` metadata that excludes the declared minimum. |

An inclusive lower bound such as `>=3.11,<4`, a compatible bound such as
`~=3.11.1`, or a version pin establishes a floor when its lowest candidate
satisfies the full declaration. Unsupported or ambiguous declarations
leave ordinary source advice available. Source checks apply to files under
the selected configuration directory. Run Peaches on a recent interpreter
to compare current syntax with an older grammar. An explicit grammar
target keeps its usual diagnostic behavior.

The standard-library catalog covers selected additions in Python 3.9
through 3.15. The checks skip relative imports, detected local modules,
and guarded import branches. Modernization proposes a review, with
conditions that cover runtime annotation consumers and other behavior
that could change. It offers no automatic edit.

Dependency advice reads metadata only from the environment running
Peaches. It skips requirements with markers, direct URLs, optional or
transitive dependencies, and missing distributions. A finding describes
one installed release, which may differ from a release selected at the
floor. Resolve and test on the minimum interpreter to verify the graph.

## Register a Python advisory

Pass trusted `Advisory` instances to `advise(..., advisories=...)` to select
evaluators explicitly. Omitting the argument runs `BUILTIN_ADVISORIES` and
the project Python compatibility checks. An explicit selection runs the
supplied source evaluators. An empty selection still reports syntax and
compilation errors. Evaluators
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

## Eager list construction before a reduction

`PCH206` reports a synchronous list comprehension passed directly to a
lexically unshadowed `sum`, `min`, `max`, `any` or `all` with a supported
argument shape. Dynamic namespace manipulation suppresses this check. A
direct lookup such as `globals()[collector_name]` still permits advice
conditional on the standard built-in. For example, `sum([len(line) for line in lines])` builds
a list holding one reference per produced length. A generator can avoid
that storage. Review whether calls, iteration, comparisons or errors
make eager evaluation necessary.

With `any` or `all`, the generator can skip later production after the
result is known. With `min`, `max` and `sum`, comparisons, key functions
and addition can run between steps of item production. A later call
argument such as `start` or `key` can also evaluate before the generator
produces items. A `StopIteration` escaping the generator body becomes a
`RuntimeError`. The advisory offers conditional alternatives and leaves
the source untouched. Measure runtime and overall peak memory on the
actual workload.

## Eager conversion before iteration

`PCH207` reports a synchronous `for` loop that uses a direct built-in
`list(iterable)` or `tuple(iterable)` conversion. For example,
`for record in list(fetch_records()):` can avoid an intermediate collection
by iterating over `fetch_records()` directly. A tuple conversion may already
reuse its input when it is an exact tuple.

Consider keeping the conversion when the loop needs a shallow snapshot or
when input consumption must finish before the loop starts. An early exit
can skip later effects or exceptions under direct iteration. The advisory
highlights explicit changes through a named input, including supported local
calls, and marks exit sites. When a loop calls other code while consuming
a possible mapping view from `keys()`, `items()` or `values()`, the advice
highlights when to keep the snapshot. Reassigning the input name alone leaves the
original iterator in place. Copies also retain references to the original
items, so changes within those objects can still be visible.

## Repeated membership checks

`PCH208` reports `in` and `not in` inside loop bodies or `while` conditions
when it recognizes an inline sequence of at least four constants or a list
or tuple uniquely bound before the loop. The inline threshold keeps small
dispatch conditions quiet. The analysis follows simple local copies to the
original sequence. A sequence can scan all n items per miss. With suitable
keys and enough repeated probes, a set built once can reduce lookup work.
Construction costs time and stores one entry per distinct key, and the
existing sequence can still serve callers that need its order or duplicates.

Keep sequence membership when keys or probes can be unhashable, when ordered
comparisons or exceptions matter, or when an index could become stale. The
advisory identifies explicit mutation sites and visible unhashable expressions
when it has that evidence. A set relies on consistent hashing and equality
and can change the order and number of comparisons. Small sequences or
occasional probes may be cheaper to scan. Measure actual runtime and peak
memory on the workload. Both advisories provide conditional alternatives for review.

## Preview a conditional generator alternative

Run `peaches advise src --preview` to see validated diffs for supported
PCH201 direct loops and PCH206 reducer calls. For Python callers,
`advise("src", preview=True).previews` returns the same diffs and any
rejection reasons. Each preview validates independently against the
original source, including grammar, encoding, suppression anchors and
whether the file changed during validation. A rejected preview makes the
command exit with status 1.

The generator can change when item production happens, which items are
produced and which exceptions reach the caller. Review the accompanying
conditions and test the proposed behavior on your workload. The command
prints previews without writing source files. For raw proposal coordinates,
use `advise("src", include_proposals=True)`. These edits are marked unsafe
and require explicit opt-in when using the low-level edit API.
