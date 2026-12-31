# Peaches documentation

Peaches checks Python syntax, runs selected lint rules, reports project
import relationships, previews validated edits, and runs trusted tests.

Install it with Python 3.12 or newer:

```sh
python -m pip install peaches
peaches --help
```

In a project with Python source under `src` and tests under `tests`:

```sh
peaches check src tests
peaches lint --profile wispsy-core-v2 src tests
peaches test tests --coverage-source src
```

Use the [rule reference](rules.md) to choose opt-in rules or configure
per-file policy. The [test runner guide](testing.md) describes supported
test styles, worker line coverage, and the explicit script collector.

```{toctree}
:maxdepth: 2

rules
core-v2
architecture
testing
verification
reports
reasoning
qualification
```
