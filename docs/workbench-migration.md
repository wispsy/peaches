# Text Workbench migration

Peaches 0.1.0 was the selected Wispsy Text Workbench. Its source, tests and
historic distribution remain available through the v0.1.0 tag.

The workflow now belongs to the independent Pretty Notebook terminal alpha in
apps/tui. It preserves the text report, table, workflow inspection, and
interactive review with explicit capability selection. Change the command
prefix from peaches to prettynb-tui for inspect, report, markdown, and review.
Start with a new checkpoint for the migrated workflow. Its Function Sequence
resolver has a new identity and fingerprint.

Peaches 0.2 starts the syntax and import inspection product. Code that imports
the old TextWorkbench can select the historical release or migrate to
prettynb_tui.TextWorkbench. The migration and new product are tracked in
[Pretty Notebook #280](https://github.com/wispsy/prettynb/issues/280) and
[Peaches #5](https://github.com/wispsy/peaches/issues/5).
