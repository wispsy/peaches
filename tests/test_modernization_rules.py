import unittest

from peaches import lint
from peaches.modernization_rules import PYI001, UP017, UP019


class ModernizationTests(unittest.TestCase):
    def test_private_stub_parameters_require_a_resolved_module_assignment(self):
        source = (
            "from typing import TypeVar as TV, ParamSpec\nimport typing_extensions as ext\n"
            "T = TV('T')\nP = ParamSpec('P')\nTs = ext.TypeVarTuple('Ts')\n"
            "_T = TV('_T')\nCustom = fake('Custom')\n"
            "def helper(TV):\n    return TV('unknown')\n"
        ).encode()
        stub, = lint(isolated=True, rules=(PYI001,), stdin_source=source, stdin_filename="types.pyi").files
        self.assertEqual([(item.code, item.span.start.line, item.edits) for item in stub.diagnostics],
                         [("PYI001", line, ()) for line in (3, 4, 5)])
        python, = lint(isolated=True, rules=(PYI001,), stdin_source=source).files
        self.assertEqual(python.diagnostics, ())

    def test_typing_text_uses_exclude_string_annotations_and_shadowing(self):
        source = (
            "import typing as types\nfrom typing_extensions import Text as Legacy\n"
            "def f(first: types.Text, second: Legacy, third: 'Legacy'): ...\n"
            "def custom(types, Legacy):\n    return types.Text, Legacy\n"
            "ignored = Legacy  # noqa: UP019\n"
        ).encode()
        file, = lint(isolated=True, rules=(UP019,), stdin_source=source, stdin_filename="sample.pyi").files
        self.assertEqual([(item.code, item.span.start.line, item.edits) for item in file.diagnostics],
                         [("UP019", 3, ()), ("UP019", 3, ())])

    def test_utc_requires_a_resolved_attribute_and_python_311(self):
        source = (
            "import datetime as dt\nfrom datetime import timezone as zone\n"
            "a = dt.timezone.utc\nb = zone.utc\nc = dt.UTC\n"
            "def custom(dt, zone):\n    return dt.timezone.utc, zone.utc\n"
            "ignored = zone.utc  # noqa: UP017\n"
        ).encode()
        for target, expected in ((10, []), (11, [("UP017", 3, ()), ("UP017", 4, ())])):
            with self.subTest(target=target):
                file, = lint(isolated=True, rules=(UP017,), stdin_source=source, feature_version=target).files
                self.assertEqual([(item.code, item.span.start.line, item.edits) for item in file.diagnostics], expected)
