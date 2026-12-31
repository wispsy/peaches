import unittest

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
