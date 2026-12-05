# Peaches

Programmable Python source verification. Peaches checks syntax and reports
static import sites as structured diagnostics or readable command output.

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

For development, run uv sync --locked and uv run python -m unittest discover -s
tests. The parser source is pinned during development ahead of its first
registry release. Release qualification requires the indexed parser dependency.

The earlier Text Workbench moved to
[Pretty Notebook's TUI alpha](https://github.com/wispsy/prettynb/tree/main/apps/tui).
See [the migration guide](docs/workbench-migration.md) for command mappings and
checkpoint compatibility. [Peaches v0.1.0](https://github.com/wispsy/peaches/tree/v0.1.0)
preserves the original source and release.
