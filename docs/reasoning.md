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
