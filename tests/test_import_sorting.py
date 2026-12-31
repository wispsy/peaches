import tempfile
import unittest
from pathlib import Path

from peaches import lint
from peaches.import_sorting import I001


class ImportSortingTests(unittest.TestCase):
    def findings(self, source, name="sample.py"):
        file, = lint(
            isolated=True, rules=(I001,), stdin_filename=name, stdin_source=source.encode("utf-8"),
        ).files
        return [(item.code, item.span.start.line, item.span.end.line, item.edits) for item in file.diagnostics]

    def test_import_order_checks_sections_aliases_and_members(self):
        self.assertEqual(self.findings(
            "import lib10 as ten\nimport lib2 as two\nimport sys\n"
            "from lib2 import lower, Class, CONST\n"
        ), [("I001", 1, 4, ())])
        self.assertEqual(self.findings(
            "from __future__ import annotations\n\nimport sys\n\n"
            "import lib2 as two\nimport lib10 as ten\n"
            "from lib2 import CONST, Class, lower\n\n"
            "from ..parent import function\nfrom . import local\n",
            "sample.pyi",
        ), [])
        self.assertEqual(self.findings("import sys, os\n"), [("I001", 1, 1, ())])

    def test_import_order_leaves_guarded_and_comment_bearing_blocks_alone(self):
        self.assertEqual(self.findings(
            "import sys  # order is intentional\nimport os\n"
            "setup()\n"
            "if condition:\n    import sys\n    import os\n"
            "import sys; import os\n"
            "setup()\n"
            "import sys\nfrom helpers import *\nimport os\n"
        ), [])
        self.assertEqual(self.findings("# isort: off\nimport sys\nimport os\n"), [])

    def test_group_spacing_is_checked_independently_of_name_order(self):
        self.assertEqual(self.findings("import os\nimport third_party\n"), [("I001", 1, 2, ())])
        self.assertEqual(self.findings("import os\n\nimport sys\n"), [("I001", 1, 3, ())])

    def test_comment_attachment_and_directive_boundaries(self):
        self.assertEqual(self.findings(
            "import sys\n# platform helpers\nimport os\n"
            "# isort: split\nimport os\nimport sys\n"
            "# isort: off\nimport sys\nimport os\n"
            "# ruff: isort: on\nimport sys\nimport os\n"
            "import sys  # isort: skip\nimport os\n"
        ), [("I001", 1, 3, ()), ("I001", 11, 12, ())])
        self.assertEqual(self.findings("import sys\nimport os\n# isort: skip_file\n"), [])
        self.assertEqual(self.findings("import os\n\n# third party\nimport external\n"), [])

    def test_only_resolved_type_checking_guards_expand_the_scope(self):
        self.assertEqual(self.findings(
            "from typing import TYPE_CHECKING as CHECK\n"
            "if CHECK:\n    import sys\n    import os\n"
            "else:\n    import sys\n    import os\n"
            "if runtime:\n    import sys\n    import os\n"
            "def inner():\n    if CHECK:\n        import sys\n        import os\n"
        ), [("I001", 3, 4, ())])
        self.assertEqual(self.findings(
            "from typing import TYPE_CHECKING\nTYPE_CHECKING = runtime\n"
            "if TYPE_CHECKING:\n    import sys\n    import os\n"
        ), [])

    def test_configured_roots_classify_first_party_stubs_and_honor_file_overrides(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "pyproject.toml"
            config.write_text(
                '[tool.peaches]\nsource-roots = ["lib"]\n[tool.peaches.lint]\nselect = ["I001"]\n'
                '[tool.peaches.lint.per-file-ignores]\n"lib/generated.pyi" = ["I001"]\n',
                encoding="utf-8",
            )
            library = root / "lib"
            library.mkdir()
            (library / "local.pyi").write_text("", encoding="utf-8")
            (library / "namespace").mkdir()
            (library / "namespace/member.py").write_text("", encoding="utf-8")
            wrong = "import local\nimport external\n"
            for name, source in (
                ("generated.pyi", wrong), ("unsorted.py", wrong),
                ("sorted.pyi", "import external\n\nimport local\nimport namespace.member\n\nfrom . import sibling\n"),
            ):
                (library / name).write_text(source, encoding="utf-8")
            report = lint(config=config)
            self.assertEqual({
                Path(file.path).name: [item.code for item in file.diagnostics] for file in report.files
            }, {"generated.pyi": [], "local.pyi": [], "member.py": [], "sorted.pyi": [], "unsorted.py": ["I001"]})
