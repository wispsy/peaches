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
  roots are retained together.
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
