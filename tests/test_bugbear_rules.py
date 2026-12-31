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

    def test_singleton_exception_tuple_excludes_starred_items(self):
        self.assertEqual(self.findings(
            "try: work()\nexcept (ValueError,) as error: handle(error)\n"
            "try: work()\nexcept* (TypeError,): recover()\n"
            "try: work()\nexcept (*errors,): recover()\n"
            "try: work()\nexcept (ValueError, TypeError): recover()\n"
            "try: work()\nexcept (ValueError,): recover()  # noqa: B013\n"
        ), [("B013", 2, ()), ("B013", 4, ())])

    def test_duplicate_exceptions_are_limited_to_plain_names(self):
        self.assertEqual(self.findings(
            "try: work()\nexcept (ValueError, TypeError, ValueError): recover()\n"
            "try: work()\nexcept* (Error, Error, Other, Other): recover()\n"
            "try: work()\nexcept (Error, TypeError): recover()\n"
            "try: work()\nexcept (Error, choose_error(), Error): recover()\n"
            "try: work()\nexcept (pkg.Error, pkg.Error): recover()\n"
            "try: work()\nexcept (Error, *types, Error): recover()\n"
        ), [("B014", 2, ()), ("B014", 4, ())])

    def test_empty_exception_tuples_do_not_include_dynamic_types_or_bare_handlers(self):
        self.assertEqual(self.findings(
            "try: work()\nexcept (): recover()\n"
            "try: work()\nexcept* (): recover()\n"
            "try: work()\nexcept: recover()\n"
            "try: work()\nexcept errors: recover()\n"
            "try: work()\nexcept (): recover()  # noqa: B029\n"
        ), [("B029", 2, ()), ("B029", 4, ())])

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

    def test_loop_captures_require_a_late_read_of_the_loop_target(self):
        self.assertEqual(self.findings(
            "async def register(source):\n"
            "    async for name, *values in source:\n"
            "        keep(lambda: (name, values))\n"
            "        keep(lambda name=name: name)\n"
            "        keep(lambda values: values)\n"
            "        (lambda: consume(name))()\n"
            "        (lambda: (yield name))()\n"
            "        def later():\n"
            "            return name\n"
            "        keep(later)\n"
            "        keep(lambda: name)  # noqa: B023\n"
            "        def shadowed():\n"
            "            name = 'local'\n"
            "            return name\n"
            "    else:\n"
            "        keep(lambda: name)\n"
            "    return lambda: name\n"
        ), [("B023", 3, ()), ("B023", 3, ()), ("B023", 7, ()), ("B023", 9, ())])

    def test_nested_loops_report_a_read_once_and_keep_distinct_scopes(self):
        self.assertEqual(self.findings(
            "for item in outer:\n"
            "    for item in inner:\n"
            "        keep(lambda: item)\n"
            "    def nested(item):\n"
            "        return lambda: item\n"
            "    keep(lambda: [item for item in other])\n"
        ), [("B023", 3, ())])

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
