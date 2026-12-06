# Peaches

Peaches verifies Python source with syntax checks, programmable lint
rules, dependency policies, and validated edit previews. It reports
findings as structured diagnostics or readable command output.

Run the current checkout on Python 3.12 or newer with `uv sync --locked`.
The published checker alpha is available as `peaches==0.2.0a1`.

    peaches check src tests
    peaches inspect src --json

    from peaches import check

    result = check("src")
    for file in result.files:
        print(file.path, file.diagnostics, file.imports)

Peaches reads and compiles syntax for verification without executing target
code. It uses the first-party parse-py3 library. Exit status 1 indicates a
source diagnostic and status 2 indicates invalid inputs or a read failure.
JSON reports use schema 1 and UTF-8 byte coordinates from parse-py3.

For development, run `uv sync --locked` and `uv run python -m unittest discover -s tests`.

See the [implementation plan](IMPLEMENTATION_PLAN.md) and [Peaches GitHub Project](https://github.com/orgs/wispsy/projects/33) for the roadmap.

## Source selection and target Python

`check` and `inspect` accept paths to `.py` and `.pyi` files or to
directories. With no paths, they scan the configured source roots, which
default to the current directory. Both commands read `[tool.peaches]` from
the current directory's `pyproject.toml` by default. Use `--config PATH`
to read a different TOML file.

```toml
[tool.peaches]
source-roots = ["src", "tests"]
exclude = ["generated", "fixtures/*.py"]
target-version = "3.12"
```

Configured roots are relative to the configuration file. Positional paths
and explicit `--source-root` arguments are relative to the working
directory. Repeat `--source-root` or `--exclude` to replace the respective
configured list. An explicit `--target-version` replaces the configured
target. Python callers can pass `config`, `source_roots`, `exclude`, or
`feature_version=12` to `check`.

Directory scans skip hidden directories, common build and environment
directories, and symlinks. Excludes use case-sensitive shell glob matching
against slash-separated paths relative to each scanned directory. A
matching directory prunes its descendants, and `*` can cross separators.
Explicit files and directories can select paths skipped by a broader scan,
including symlinks. Files are deduplicated by resolved path, keeping the
first spelling, and reported in sorted path order.

Target selection asks the host parser to approximate the chosen grammar.
`PY003` means that approximation rejected the source. Compilation of a
successfully parsed tree still runs on the host, and host compiler errors
use `PY001`. For exact compatibility, run Peaches with the target interpreter.

Use `--json-schema 2` for severity, categories, and diagnostic evidence.
See the [report contract](docs/reports.md) for fields, coordinates and exit codes.

File analysis shares one parse for syntax, source, tokens, and import sites.
The rule-facing source context presents immutable records and a defensive AST
snapshot. Its cached lexical scope tree exposes modules, functions, classes,
lambdas, comprehensions, and explicit global and nonlocal declarations.
Scopes describe syntax and do not resolve names or model annotation scopes.
Undecodable files have a decoding diagnostic and empty source facts. Files
with syntax or compile errors have no AST or scope; compile-only failures
retain the tokens from parsing.

To write or enable Python checks, see [Python rules](docs/rules.md).

Use [the project import graph](docs/architecture.md) to trace static imports,
including unresolved and ambiguous dependencies across source roots.

See the [qualification results](docs/qualification.md) for measured Ruff
overlap, startup timings, and the editor integration scope.
