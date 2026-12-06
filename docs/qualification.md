# Lint compatibility and editor qualification

## Ruff overlap

The comparison uses Ruff 0.17.4 with `W291` and `W293` explicitly enabled.
The overlap covers trailing ASCII spaces and tabs on nonblank lines outside
string literals. Both tools locate the same text and offer a safe removal
on the ordinary and Unicode cases. To map locations, convert Ruff's
one-based character columns to Peaches' zero-based UTF-8 byte columns.

| Case | Peaches | Ruff |
| --- | --- | --- |
| Spaces after an ASCII assignment | `PCH001`, bytes 5–7 | `W291`, columns 6–8 |
| Tab after an assignment containing `é` | `PCH001`, bytes 6–7 | `W291`, columns 6–7 |
| Blank line containing a tab | No finding | `W293`, safe fix |
| Whitespace inside a multiline string | No finding | Two `W291` findings, unsafe fixes |
| Trailing whitespace with `# noqa: W291` | `PCH001`, safe fix | Suppressed |
| Function-local `global` declaration | `PCH101` | Outside the selected Ruff codes |

Endpoints are half-open. The evidence covers these fixtures and establishes
no broader Ruff rule or suppression compatibility.

## Startup and changed-file cost

Nine fresh CLI processes per workload on macOS 27.2.1 arm64 and CPython
3.14.7. Durations include process startup, source reads, analysis, and JSON
serialization. The filesystem cache was left in its normal state. The
changed-file measurement passes only that file to lint. It uses no
persistent cache and makes no incremental project-graph claim.

| Repository and scope | Files | Full lint, median (range) | Changed-file lint, median (range) | Full architecture, median (range) |
| --- | ---: | ---: | ---: | ---: |
| Pretty Notebook library at `5dc06a3` | 64 | 464.5 ms (444.5–587.3) | 74.3 ms (73.2–80.4) | 674.3 ms (659.6–739.2) |
| serve-asgi library at `dc7bcda` | 15 | 126.4 ms (122.9–128.7) | 70.0 ms (68.5–72.6) | 155.1 ms (152.3–159.5) |

Reproduce with the sibling repositories at those revisions and the Ruff
binary above installed on `PATH`.

```sh
uv run python scripts/qualify_adoption.py \
  --project "Pretty Notebook" ../prettynb/src prettynb/cli.py \
  --project serve-asgi ../serve-asgi/src serve_asgi/http.py
```

## Next adapter

Implement an on-save editor task for one Python file using
`peaches lint FILE --json-schema 2`. Map UTF-8 byte columns to the editor's
coordinate system and replace that file's findings on each save. Treat
exit 1 as a report with findings and exit 2 as an invocation failure.
The observed single-file runs support this starting point. Keep full
architecture analysis in a project-level command so the editor doesn't
rebuild the graph on every save.
