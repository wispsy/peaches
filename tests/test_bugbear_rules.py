import tempfile
import unittest
from pathlib import Path

from peaches import lint
from peaches.bugbear_rules import BUGBEAR_RULES


class BugbearRuleTests(unittest.TestCase):
    def findings(self, source, name="sample.py"):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / name
            path.write_bytes(source.encode("utf-8"))
            file, = lint(path, isolated=True, rules=BUGBEAR_RULES).files
        return [(item.code, item.span.start.line, item.edits) for item in file.diagnostics]

    def test_constant_attribute_names_require_resolved_builtins_and_exact_arguments(self):
        self.assertEqual(self.findings(
            "import builtins as basic\n"
            "from builtins import setattr as put\n"
            "value = getattr(obj, 'café')\n"
            "put(obj, '__dict__', {})\n"
            "basic.setattr(obj, 'value', 1)  # noqa: B010\n"
            "getattr(obj, 'missing', fallback)\n"
            "getattr(obj, name)\n"
            "getattr(obj, 'class')\n"
            "getattr(obj, 'K')\n"
            "getattr(obj, '__private')\n"
            "getattr(obj, 'dash-name')\n"
            "put(obj, 'value', *values)\n"
            "put(obj, name='value', value=2)\n"
            "def wrapper(getattr, put):\n"
            "    return getattr(obj, 'value'), put(obj, 'value', 1)\n"
        ), [("B009", 3, ()), ("B010", 4, ())])

    def test_mutable_defaults_keep_their_defining_scope_and_noqa(self):
        self.assertEqual(self.findings(
            "from collections import deque as queue\n"
            "from typing import Sequence\n"
            "async def fetch(café=[], /, *, pending=queue(), status=None): ...\n"
            "def annotate(items: Sequence[int] = []): ...\n"
            "def intentional(cache={}): ...  # noqa: B006\n"
            "def wrapper(list):\n"
            "    def custom(default=list()): ...\n"
            "    def nested(default={key: key for key in ()}): ...\n"
            "extract = lambda values=[]: values\n"
        ), [("B006", 3, ()), ("B006", 3, ()), ("B006", 4, ()), ("B006", 8, ())])

    def test_contextvar_imports_and_uncertain_calls(self):
        self.assertEqual(self.findings(
            "import contextvars as ctx\n"
            "from contextvars import ContextVar as Slot\n"
            "first = ctx.ContextVar('first', default=set())\n"
            "second = Slot('second', default={})\n"
            "def custom(Slot):\n"
            "    return Slot('third', default=[])\n"
            "fourth = Slot('fourth', default=())\n"
            "fifth = Slot('fifth', **settings)\n"
        ), [("B039", 3, ()), ("B039", 4, ())])
        self.assertEqual(self.findings(
            "from contextvars import ContextVar\n"
            "ContextVar = choose_factory()\n"
            "slot = ContextVar('slot', default=[])\n"
            "if enabled:\n"
            "    from collections import deque\n"
            "def guarded(x=deque()): ...\n"
        ), [])
        self.assertEqual(self.findings(
            "from contextvars import ContextVar\n"
            "slot = ContextVar('slot', default=[])\n"
            "def example(default=[]): ...\n",
            "sample.pyi",
        ), [("B039", 2, ())])
