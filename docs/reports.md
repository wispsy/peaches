# Diagnostic reports

`peaches check --json` and `peaches inspect --json` default to schema 1.
`peaches lint --json` and `peaches arch --json` default to schema 2.
The file records contain `path`, `diagnostics` and `imports`. Each
diagnostic contains `code`, `message` and `span`.

Select schema 2 with `--json-schema 2` or `ProjectReport.to_dict()`. It
preserves the schema-1 fields and adds these diagnostic fields.

| Field | Meaning |
| --- | --- |
| `code` | Stable identifier for a check. `PY001` covers syntax or host compilation, `PY002` covers source decoding, and `PY003` covers approximate target grammar rejection. |
| `severity` | `error`, `warning` or `info`. |
| `category` | `syntax`, `compatibility`, `correctness`, `style` or `architecture`. |
| `explanation` | Additional context, or `null`. |
| `evidence` | Ordered short observations supporting the report. |
| `related` | Ordered records with a `path`, `span` and `message`. |
| `edits` | Ordered proposals in the diagnostic's own file. Each has a `span`, the `expected` original text, the `replacement` text, and `safety` (`safe` or `unsafe`). |

Spans are half-open. Each endpoint has a one-based `line`, a zero-based
UTF-8 `byte_column` and a zero-based UTF-8 `byte_offset` in the decoded
source. This coordinate system also applies to sources declared in other
encodings. Paths are sorted by their reported spelling. Within a file,
imports and diagnostics are ordered by source position, with diagnostic
identifiers breaking ties.

Exit status is 0 when no errors are reported, 1 when at least one error is
reported, and 2 when inputs are invalid or the operation cannot be
completed. Input and I/O errors go to standard error.

`peaches lint -` reads one input from standard input and reports `stdin.py`
as its path. `--stdin-filename PATH` gives it a `.py`, `.pyi`, or eligible
`pyproject.toml` path. The name selects per-file lint settings, relative
TOML references, and configured force exclusions. The content always
comes from stdin. Use `-` as the sole positional input. An empty stream
is an empty source file. Markdown, notebooks and Ruff configurations are
outside lint's supported inputs. Explicit paths to those formats exit 2.

Schema 2 can include `suppressed`, with the same record format as
`diagnostics`. It appears when a versioned profile, Python suppression
audit, or TOML metadata directive records hidden findings. Those findings
do not contribute to the exit status.

See the [schema-1 fixture](report-v1.json) and the [schema-2 fixture](report-v2.json)
for the report for `b.py` containing `é = 0; return 1`, followed by a newline,
and an empty `a.pyi`.

## Advice reports

`peaches advise --json` emits version 1 of the advice report. The Python
equivalent is `AdviceReport.to_dict()`. The report has `schema`, `passed`,
and `files` fields. Each file has a `path`, `diagnostics` in the detailed
diagnostic format above, and `assessments` ordered by observation span.

A project dependency finding appears in a final file record for the
selected TOML configuration. Its zero-width span at the beginning of
the file denotes project-level evidence.

An assessment includes its `code`, `observation`, and ordered `evidence`,
`assumptions`, `inferences`, `consequences`, and `alternatives`. The
`recommendation` is either a record or `null`. Observation spans and
optional evidence spans use the same coordinates as diagnostics. Claim
certainty is a string. References to evidence, assumptions, and
alternatives use their IDs within the assessment. See the
[reasoning contract](reasoning.md) for what these records mean.

An assessment is informational. The `passed` field and exit status reflect
source diagnostics, with the same input-error behavior as `check`. See the
[advice JSON fixture](advice-v1.json) for `loop.py` containing
`for i in [n for n in items]: pass` followed by a newline.

With `--preview`, the report also has a `previews` array. Each record names
the `path`, advisory `code`, observation `span`, and `alternative` ID.
A successful preview includes a unified `diff`. A rejected preview has
a `problem` and a null `diff`, and makes `passed` false.

## Test reports

`peaches test --json` emits a schema-1 report with discovery, execution,
and captured output. `peaches test --events` emits schema-1 JSON Lines
while the worker is running. See [test execution](testing.md) for fields,
event ordering, and exit statuses.
