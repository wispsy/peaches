<table>
  <tr>
    <td><img src="https://raw.githubusercontent.com/wispsy/peaches/main/docs/assets/peaches-avatar.png" width="75" alt="" /></td>
    <td>
      <h1>peaches</h1>
      <a href="https://github.com/wispsy/peaches/commits/main/"><img src="https://img.shields.io/github/checks-status/wispsy/peaches/main?label=CI%20%F0%9F%8D%91" alt="CI 🍑" /></a>
      <a href="https://pypi.org/project/peaches/"><img src="https://img.shields.io/pypi/v/peaches?label=pypi" alt="pypi" /></a>
      <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/python-3.12%2B-blue" alt="python 3.12+" /></a>
    </td>
  </tr>
</table>

Peaches verifies Python source with syntax checks, programmable lint
rules, dependency policies, and validated edit previews. Its opt-in advice
explains implementation trade-offs with source evidence and conditions.
Its test runner discovers and runs trusted unittest suites and native
Python test functions in a subprocess.

Peaches requires Python 3.12 or newer.

## Installation

```sh
python -m pip install peaches
peaches --help
```

### Homebrew

```sh
brew tap wispsy/tap
brew install peaches
```

### Shell installer

On macOS and Linux, install with Python 3.12 or newer. The installer links
`peaches` under `~/.local/bin`. Set `PYTHON` to select another interpreter.

```sh
curl -fsSL https://raw.githubusercontent.com/wispsy/peaches/v0.20.0/install.sh | sh
```

## Quickstart

```sh
printf 'print("hello")\n' > hello.py
peaches check hello.py
```

For development, use [Evok](https://github.com/wispsy/evok) 0.19.0 or
`uv sync --locked`. Build the declared wheel and source distribution with
`ev build --backend declared` or `uv build --no-sources`.

    peaches check src tests
    peaches inspect src --json
    peaches lint src --json
    peaches arch --source-root src
    peaches fix src
    peaches advise src --json
    peaches test tests --json
    peaches verify --json

    from peaches import check

    result = check("src")
    for file in result.files:
        print(file.path, file.diagnostics, file.imports)

Peaches reads and compiles syntax for static verification without executing
target code. It uses parse-py3 for Python and parse-toml for project metadata. Metadata
checks reuse Evok's packaging primitives. For static report commands,
exit 1 indicates an error diagnostic and exit 2 indicates an invocation
failure. JSON uses UTF-8 byte coordinates. `check` and `inspect` default to
schema 1, while `lint` and `arch` default to schema 2.

See [reasoning and advice](docs/reasoning.md) for the `advise` command and
programmable assessment records.

For test discovery, filtering, structured results, and live events, see
[test execution](docs/testing.md).

Set the stages in `[tool.peaches.verify]` and run `peaches verify` for a
[combined verification report](docs/verification.md).

For a project managed by [Evok](https://github.com/wispsy/evok), add
Peaches to the project's dependencies and run it with `ev exec`.

```sh
ev install
ev sync
ev exec peaches verify
ev build
```

See the [development workflow](docs/qualification.md#develop-with-evok) for
bootstrapping Evok or developing independently with uv.

See the [documentation](docs/index.md), [implementation plans](IMPLEMENTATION_PLAN.md), and [Peaches GitHub Project](https://github.com/orgs/wispsy/projects/33) for the roadmap.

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
including symlinks. Set `force-exclude = true` in `[tool.peaches]` to
enforce the configured globs against all paths under the configured source
roots, including explicitly named files and subdirectories. Files are
deduplicated by resolved path, keeping the first spelling, and reported in
sorted path order.

Set `respect-gitignore = true` to apply Git's ignore rules to discovered
sources inside the worktree containing the configuration file. This mode
uses the installed `git` executable and observes nested ignore files and
negated patterns. Explicit files bypass Git ignore rules. The
`force-exclude` setting applies Peaches' configured globs to those files.

Target selection asks the host parser to approximate the chosen grammar.
`PY003` means that approximation rejected the source. Compilation of a
successfully parsed tree still runs on the host, and host compiler errors
use `PY001`. Run the project's tests on the target interpreter to verify
runtime compatibility. `peaches advise` reads the declared Python floor
and explains supported modernization candidates and possible compatibility gaps.

Use `--json-schema 2` for severity, categories, and diagnostic evidence.
See the [report contract](docs/reports.md) for fields, coordinates and exit codes.

An analysis session parses each selected source once and streams its context
to the consumer. Check and lint retain file reports. Architecture retains
module identities, conditional import locations, and file reports for graph
resolution. Fix previews retain original bytes for validated edits. The
rule-facing context presents immutable records and an independent AST
snapshot. Its cached lexical scope tree exposes modules, functions, classes,
lambdas, comprehensions, and explicit global and nonlocal declarations.
Scopes describe syntax and do not resolve names or model annotation scopes.
Rules can request [lexical binding facts](docs/rules.md#python-binding-facts)
for declarations and their owners.
Undecodable files have a decoding diagnostic and empty source facts. Files
with syntax or compile errors have no AST or scope; compile-only failures
retain the tokens from parsing.

Select Core v2 explicitly with `peaches lint --profile wispsy-core-v2`.
Additional opt-in rules cover async correctness, Bugbear, security,
simplification, import sorting, and typing modernization. See
[Python rules](docs/rules.md) for rule selection, severity, suppressions, and
edit previews.

Use [the project import graph](docs/architecture.md) to trace static imports,
including unresolved and ambiguous dependencies across source roots.

See the [qualification results](docs/qualification.md) for measured Ruff
overlap, startup timings, and the editor integration scope.
