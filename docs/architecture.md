# Project imports

Pass explicit import roots to map files to module names.

```python
from peaches import build_import_graph

graph = build_import_graph(source_roots=["src", "plugins"], external_modules=["requests"])
for edge in graph.edges:
    print(edge.source.name, edge.requested, edge.resolution, edge.candidates)
```

Roots can also come from `[tool.peaches].source-roots`. The deepest
containing root defines the name of a file under overlapping roots.
An edge's `span` locates the import statement and `requested` preserves
the imported name. Relative imports resolve in the source module's package.
For `from package import name`, a discovered submodule takes precedence,
with a fallback to the package or module exporting the name. This is a
static dependency model and does not verify the exported attributes.

- Local imports have source candidates. Namespace portions from several
  roots are retained together. Concrete parents shadow namespace portions
  at the same name. Children resolve through the remaining package paths.
- Competing concrete modules are ambiguous. An adjacent implementation
  takes precedence over its stub for resolving imports.
- The host standard library and configured external top-level names are
  classified external when the same top-level name is absent locally.
- Other names and out-of-package relative imports are unresolved.

The graph records imports under control flow, including type-checking
guards and exception handlers, as conditional. Function-local imports
also appear as static edges. Syntax failures appear in `graph.report`.
Only discovered files participate in resolution. Runtime import hooks,
top-level dynamic path changes, and expression-based imports are outside
the graph.

## Dependency policy

Add a policy to `pyproject.toml` and run `peaches arch --json` to inspect
its findings.

```toml
[tool.peaches]
source-roots = ["src"]

[tool.peaches.architecture]
severity = "warning"
cycles = true
include-conditional = true

[[tool.peaches.architecture.deny]]
from = "example.domain"
to = "example.web"
```

Prefixes match the named module and its descendants. A denied dependency
(`PCH301`) reports the import location and names both modules. A cycle
(`PCH302`) lists its path and includes related locations for the remaining
edges. Cycle analysis reports paths found by depth-first traversal and
ignores self-edges such as imports from a package's own initializer.
Only resolved local dependencies participate. Syntax errors still fail the
run. Change severity to `error` after reviewing the report to enforce it.

In Python, pass an `ArchitecturePolicy` to `check_architecture`, or reuse
an existing graph by calling `evaluate_architecture(graph, policy)`.

### Advisory pilot on Pretty Notebook

The pilot ran against the 64 library files under `src` at Pretty Notebook
commit `5dc06a3081e4ffe1237083805f7e60f9eb332c8a`. The two proposed
boundaries disallowed imports from `prettynb.models` and
`prettynb._internal` to `prettynb.commands`. Neither boundary reported
a violation. The graph contained 658 edges, of which 300 resolved locally.

Cycle analysis reported 18 paths with conditional edges enabled and 14
with them disabled. Manual inspection found a function-local import in
each path. For example, `prettynb.cli` imports `prettynb.commands.remote`
at module scope, and the reverse dependency appears inside the command's
function. Likewise, the deployment-to-containers edge runs inside a
function. These are static cycles with deferred edges. Treating them as
import-time failures would give false positives. Leave cycle reporting
advisory and qualify import-time cycle filtering before enforcing this
policy in Pretty Notebook CI.
