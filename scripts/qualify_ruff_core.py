"""Compare the opt-in Peaches correctness rules with Ruff."""

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

_CODES = ("F401", "F403", "F811", "F821", "F822", "F823", "F841", "W291")
_BINDING_CODES = ("F401", "F403", "F405", "F811", "F821", "F822", "F823", "F841", "F842")
_BINDINGS = {
    "used_replacement": ("import json\nimport json\nprint(json)\n", {"F811"}),
    "read_between_replacements": (
        "import json\nimport json\nprint(json)\nimport json\n", {"F811"},
    ),
    "assignment_replaces_import": ("import json\njson = 1\nprint(json)\n", {"F811"}),
    "assignment_reads_import": ("import json\njson = json.dumps(1)\nprint(json)\n", set()),
    "conditional_alternatives": (
        "try:\n    import fast_json as json\nexcept ImportError:\n    import json\nprint(json)\n",
        set(),
    ),
    "nonlocal_and_late_module_read": (
        "def outer():\n    name = 1\n    def inner():\n        nonlocal name\n"
        "        return name, later\n    return inner\nlater = 1\n",
        set(),
    ),
    "unused_local_annotation": ("def example():\n    missing: int\n    return 1\n", {"F842"}),
    "stub_exports.pyi": (
        "from pathlib import Path as Path\nfrom typing import Any\n"
        "def function(path: Path) -> Any: ...\n",
        set(),
    ),
    "suppressed_replacement": ("import json\nimport json  # noqa: F811\nprint(json)\n", set()),
    "dynamic_namespace": ("import os\nprint(globals())\n", {"F401"}),
    "unused_import": ("import json\n", {"F401"}),
    "guarded_import_used": (
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from pathlib import Path\n"
        "def load(path: 'Path'): ...\n",
        set(),
    ),
    "guarded_import_unused": (
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from pathlib import Path\n",
        {"F401"},
    ),
    "stub_reexport_and_unused_import.pyi": (
        "from pathlib import Path as Path\nfrom uuid import UUID\n__all__ = ['Path']\n",
        {"F401"},
    ),
    "stub_replacement.pyi": (
        "from pathlib import Path\nfrom pathlib import Path as Path\n__all__ = ['Path']\n",
        {"F811"},
    ),
    "defined_names": ("from sample import present\nprint(present)\n", set()),
    "undefined_name": ("print(missing)\n", {"F821"}),
    "undefined_export": ("__all__ = ['missing']\n", {"F822"}),
    "literal_exports": ("exported = 1\n__all__ = ['exported', 'missing']\n", {"F822"}),
    "quoted_forward_annotation": (
        "from __future__ import annotations\n"
        "def create() -> 'Later': ...\nclass Later: ...\n",
        set(),
    ),
    "late_module_and_missing_read": (
        "def read():\n    return later, absent\nlater = 1\n",
        {"F821"},
    ),
    "annotation_then_local_read": (
        "value = 1\ndef read():\n    value: int\n    print(value)\n    value = 2\n",
        {"F821"},
    ),
    "annotation_then_local_assignment": (
        "value = 1\ndef read():\n    value: int\n    value = 2\n    return value\n",
        set(),
    ),
    "defined_export": ("name = 1\n__all__ = ['name']\n", set()),
    "local_read_before_binding": (
        "name = 1\ndef sample():\n    print(name)\n    name = 2\n    return name\n", {"F823"},
    ),
    "local_read_after_binding": ("def sample():\n    name = 2\n    return name\n", set()),
    "unused_local": ("def sample():\n    unused = 1\n    return 2\n", {"F841"}),
    "used_annotation": ("def sample():\n    name: int\n    name = 2\n    return name\n", set()),
    "wildcard_scope": ("from sample import *\nprint(maybe)\n", {"F403", "F405"}),
}
# Dynamic namespace inspection could use any import. Peaches deliberately
# declines to diagnose an unused import in this case.
_BINDING_DIFFERENCES = {
    "dynamic_namespace": {("F401", 1, 8)},
    "guarded_import_unused": {("F401", 3, 25)},
    "stub_replacement.pyi": {("F811", 2, 29)},
    "annotation_then_local_read": {("F821", 4, 11)},
}

_BUGBEAR_CODES = ("B006", "B009", "B010", "B013", "B014", "B023", "B029", "B039")
_BUGBEAR = {
    "mutable_defaults": (
        "from collections import deque as queue\n"
        "async def sample(café=[], /, *, pending=queue(), maybe=None): ...\n"
        "def mappings(cache={key: key for key in ()}, *, seen=set()): ...\n"
        "def intentional(cache={}): ...  # noqa: B006\n",
        {"B006"},
    ),
    "mutable_contextvar": (
        "import contextvars as ctx\nfrom contextvars import ContextVar as Slot\n"
        "café = ctx.ContextVar('a', default={})\n"
        "slot = Slot('b', default=list())\n"
        "def fake(Slot):\n    return Slot('c', default=[])\n",
        {"B039"},
    ),
    "immutable_or_dynamic_defaults": (
        "from contextvars import ContextVar\ndef list(): ...\n"
        "def plain(value=None, *, data=(1, 2), factory=list()): ...\n"
        "plain_slot = ContextVar('a', default=())\n"
        "unknown_slot = ContextVar('a', **kwargs)\n"
        "make = lambda data=[]: data\n",
        set(),
    ),
    "mutable_read_only_annotation": (
        "from typing import Sequence\ndef sample(values: Sequence[int] = []): ...\n",
        set(),
    ),
    "mutable_stub_defaults.pyi": (
        "from contextvars import ContextVar\n"
        "slot = ContextVar('slot', default=[])\n"
        "def example(default=[]): ...\n",
        {"B039"},
    ),
    "literal_attribute_calls": (
        "import builtins as basic\nfrom builtins import setattr as put\n"
        "value = getattr(item, 'café')\n"
        "put(item, 'name', value)\n"
        "basic.setattr(item, 'title', value)\n",
        {"B009", "B010"},
    ),
    "dynamic_attribute_controls": (
        "getattr(item, key)\ngetattr(item, 'name', None)\ngetattr(item, 'class')\n"
        "setattr(item, 'dash-name', value)\ngetattr(item, '__private')\n"
        "def fake(getattr, setattr):\n"
        "    return getattr(item, 'name'), setattr(item, 'name', 'value')\n",
        set(),
    ),
    "attribute_rewrite_boundaries": (
        "getattr(item, 'K')\nsetattr(item, 'value', *values)\n",
        {"B009", "B010"},
    ),
    "late_loop_target": (
        "async def collect(source):\n"
        "    async for café, *rest in source:\n"
        "        keep(lambda: (café, rest))\n"
        "        def callback():\n"
        "            return café\n"
        "        keep(callback)\n",
        {"B023"},
    ),
    "bound_loop_target": (
        "for item in source:\n"
        "    keep(lambda item=item: item)\n"
        "    (lambda: process(item))()\n"
        "    def callback(item):\n"
        "        return item\n"
        "    keep(callback)\n"
        "keep(lambda: item)\n",
        set(),
    ),
    "loop_capture_boundaries": (
        "for item in source:\n"
        "    (lambda: (yield item))()\n"
        "    keep(lambda: [item for _ in other])\n"
        "else:\n"
        "    keep(lambda: item)\n",
        {"B023"},
    ),
    "exception_tuples": (
        "try: work()\nexcept (ValueError,) as error: recover(error)\n"
        "try: work()\nexcept* (TypeError,): recover()\n"
        "try: work()\nexcept (ValueError, TypeError, ValueError): recover()\n"
        "try: work()\nexcept (): recover()\n"
        "try: work()\nexcept* (): recover()\n",
        {"B013", "B014", "B029"},
    ),
    "exception_tuple_controls": (
        "try: work()\nexcept: recover()\n"
        "try: work()\nexcept (ValueError, TypeError): recover()\n"
        "try: work()\nexcept (*types,): recover()\n"
        "try: work()\nexcept (): recover()  # noqa: B029\n",
        set(),
    ),
    "dynamic_exception_types": (
        "try: work()\nexcept (pkg.Error, pkg.Error): recover()\n"
        "try: work()\nexcept (Error, *types, Error): recover()\n",
        {"B014"},
    ),
}
# A read-only interface annotation does not change the shared object.
_BUGBEAR_ADDITIONS = {
    "mutable_read_only_annotation": [("B006", 2, 36)],
    "loop_capture_boundaries": [("B023", 2, 21)],
}
_BUGBEAR_DIFFERENCES = {
    "attribute_rewrite_boundaries": {("B009", 1, 1), ("B010", 2, 1)},
    "loop_capture_boundaries": {("B023", 3, 19), ("B023", 5, 18)},
    "dynamic_exception_types": {("B014", 2, 8), ("B014", 4, 8)},
}

_SIMPLIFICATION_CODES = ("SIM101", "SIM102", "SIM103", "SIM208", "SIM210", "SIM211")
_SIMPLIFICATION = {
    "repeated_instance_checks": (
        "import builtins as basic\nfrom builtins import isinstance as check\n"
        "value = ready or basic.isinstance(café, str) or check(café, (bytes, int))\n",
        {"SIM101"},
    ),
    "instance_check_controls": (
        "value = isinstance(first, str) or isinstance(second, str)\n"
        "both = isinstance(item, str) and isinstance(item, bytes)\n"
        "spread = isinstance(item, str) or ready or isinstance(item, bytes)\n"
        "def custom(isinstance):\n"
        "    return isinstance(item, str) or isinstance(item, bytes)\n",
        set(),
    ),
    "instance_check_dynamic_receiver": (
        "same = isinstance(fetch(), str) or isinstance(fetch(), bytes)\n",
        {"SIM101"},
    ),
    "nested_conditions": (
        "def nested(outer, inner):\n    if outer:\n        if inner:\n            work()\n",
        {"SIM102"},
    ),
    "boolean_returns": (
        "def explicit(check):\n    if check():\n        return True\n    else:\n        return False\n"
        "async def implicit(check):\n    if await check():\n        return False\n    return True\n",
        {"SIM103"},
    ),
    "conditional_controls": (
        "def conditional():\n"
        "    if outer:\n        if inner:\n            work()\n        else:\n            retry()\n"
        "    if ready:\n        return 1\n    return False\n"
        "def ignore():\n"
        "    if ready:  # noqa: SIM103\n        return True\n    return False\n",
        set(),
    ),
    "boolean_expressions": (
        "if not not café: process()\n"
        "while not (not next_item()): process()\n"
        "value = True if café else False\n"
        "value = False if café else True\n",
        {"SIM208", "SIM210", "SIM211"},
    ),
    "boolean_expression_controls.pyi": (
        "numeric = 1 if ready else 0\n"
        "non_boolean = False if ready else 1\n"
        "same = True if ready else True\n"
        "ignored = False if ready else True  # noqa: SIM211\n",
        set(),
    ),
    "double_negation_value": (
        "flag = not not value\n",
        {"SIM208"},
    ),
}
_SIMPLIFICATION_DIFFERENCES = {
    "instance_check_dynamic_receiver": {("SIM101", 1, 8)},
    "double_negation_value": {("SIM208", 1, 8)},
}

_SECURITY_CODES = ("S102", "S110", "S112")
_SECURITY = {
    "discard_broad_exceptions": (
        "import builtins as basic\nfrom builtins import BaseException as Broad\n"
        "try: work()\nexcept: pass\n"
        "try: work()\nexcept* Broad: pass\n"
        "for item in items:\n    try: work()\n    except (ValueError, basic.Exception): continue\n",
        {"S110", "S112"},
    ),
    "handle_or_narrow_exceptions": (
        "try: work()\nexcept OSError: pass\n"
        "try: work()\nexcept Exception: log_error()\n"
        "try: work()\nexcept Exception: pass  # noqa: S110\n"
        "def custom(Exception):\n    try: work()\n    except Exception: pass\n"
        "for item in items:\n    try: work()\n    except ValueError: continue\n",
        set(),
    ),
    "resolved_exec_calls": (
        "import builtins as basic\nfrom builtins import exec as run_code\n"
        "exec('pass')\nbasic.exec('pass')\nrun_code('pass')\n",
        {"S102"},
    ),
    "exec_call_controls": (
        "def custom(exec, basic):\n    exec('pass')\n    basic.exec('pass')\n"
        "reference = exec\nexec('pass')  # noqa: S102\n",
        set(),
    ),
    "uncertain_exec_identity": (
        "from other import *\nexec('pass')\n"
        "if allowed:\n    from builtins import exec as run_code\nrun_code('pass')\n",
        {"S102"},
    ),
}
_SECURITY_DIFFERENCES = {"uncertain_exec_identity": {("S102", 2, 1), ("S102", 5, 1)}}

_SORT_IMPORTS = {
    "out_of_order_imports": (
        "import sample10 as ten\nimport sample2 as two\nimport sys\n"
        "from sample2 import lower, Class, CONST\n",
        {"I001"},
    ),
    "ordered_import_groups.pyi": (
        "from __future__ import annotations\n\nimport sys\n\n"
        "import external\nfrom external import CONST, Class, lower\n\n"
        "import local_fixture\n\nfrom ..parent import function\nfrom . import sibling\n",
        set(),
    ),
    "first_party_group_spacing": (
        "import external\nimport local_fixture\n",
        {"I001"},
    ),
    "continued_from_import": (
        "from external import (\n    lower,\n    CONST,\n)\n",
        {"I001"},
    ),
    "import_sorting_disable": (
        "# isort: off\nimport sys\nimport os\n",
        set(),
    ),
    "commented_and_guarded_imports": (
        "import sys  # chosen order\nimport os\n\n"
        "if available:\n    import sys\n    import os\n",
        {"I001"},
    ),
    "attached_comment_imports": (
        "import sys\n# platform helpers\nimport os\n",
        {"I001"},
    ),
    "import_sort_split": (
        "import sys\n\n# isort: split\nimport os\n",
        set(),
    ),
    "import_sort_toggle": (
        "# isort: off\nimport sys\nimport os\n# isort: on\nimport sys\nimport os\n",
        {"I001"},
    ),
    "type_checking_imports.pyi": (
        "from typing import TYPE_CHECKING as CHECK\n\nif CHECK:\n    import sys\n    import os\n",
        {"I001"},
    ),
    "namespace_import_groups": ("import external\n\nimport local_namespace.member\n", set()),
}
_SORT_IMPORTS_DIFFERENCES = {"commented_and_guarded_imports": {("I001", 1, 1), ("I001", 5, 5)}}

_MODERNIZATION = {
    "utc_aliases": (
        "import datetime as dt\nfrom datetime import timezone as zone\na = dt.timezone.utc\nb = zone.utc\n",
        {"UP017"},
    ),
    "utc_before_python_311": ("import datetime as dt\na = dt.timezone.utc\n", set()),
    "typing_aliases": (
        "import typing as t\nfrom typing_extensions import Text as TextAlias\n"
        "def show(first: t.Text, second: TextAlias) -> TextAlias: ...\n",
        {"UP019"},
    ),
    "private_stub_parameters.pyi": (
        "from typing import TypeVar as TV, ParamSpec\nimport typing_extensions as te\n"
        "T = TV('T')\nP = ParamSpec('P')\nParams = te.TypeVarTuple('Params')\n_T = TV('_T')\n",
        {"PYI001"},
    ),
    "shadowed_names": (
        "from typing import TypeVar as TV\nT = TV('T')\n"
        "def custom(datetime, typing):\n    return datetime.timezone.utc, typing.Text\n",
        set(),
    ),
}

_ASYNC_CODES = (
    "ASYNC100", "ASYNC105", "ASYNC115", "ASYNC116", "ASYNC210", "ASYNC220", "ASYNC221", "ASYNC222",
    "ASYNC230", "ASYNC251",
)
_ASYNC = {
    "checkpoint_free_scopes_and_literal_sleeps": (
        (
            "from asyncio import timeout as deadline\nimport trio\nfrom anyio import sleep as pause\n"
            "async def work():\n    async with deadline(1):\n        pass\n"
            "    with trio.move_on_after(5):\n        async def deferred(): await pause(1)\n"
            "    await pause(delay=0)\n    await trio.sleep(86_401)\n"
        ),
        {"ASYNC100", "ASYNC115", "ASYNC116"},
    ),
    "checkpoint_and_sleep_controls": (
        (
            "import asyncio, anyio, trio\nasync def work(delay, manager):\n"
            "    async with asyncio.timeout(1):\n        await anyio.sleep(delay)\n"
            "    with trio.move_on_after(1):\n        yield 1\n"
            "    await anyio.sleep(86_400)\n    await trio.sleep(float('inf'))\n"
            "    await asyncio.sleep(0)\n    with manager(1): pass\n"
        ),
        set(),
    ),
    "float_zero_sleep": (
        "import anyio\nasync def work():\n    await anyio.sleep(0.0)\n",
        set(),
    ),
    "python_310_timeout": (
        "import asyncio\nasync def work():\n    async with asyncio.timeout(1): pass\n",
        {"ASYNC100"},
    ),
    "blocking_http_and_process_calls": (
        (
            "import urllib.request\nfrom urllib.request import urlopen as fetch\n"
            "import httpx as http\nfrom subprocess import Popen, run as run_process\n"
            "from os import waitpid\nasync def work():\n"
            "    urllib.request.urlopen('resource')\n    fetch('resource')\n    http.get('resource')\n"
            "    Popen('command')\n    run_process('command')\n    waitpid(1, 0)\n"
        ),
        {"ASYNC210", "ASYNC220", "ASYNC221", "ASYNC222"},
    ),
    "nonblocking_http_and_process_calls": (
        (
            "from httpx import AsyncClient\nimport asyncio\nfrom subprocess import run\n"
            "async def work(command, child):\n    await asyncio.to_thread(run, command)\n"
            "    await asyncio.create_subprocess_exec(command)\n    await child.wait()\n"
            "    async with AsyncClient() as client:\n        await client.get('resource')\n"
        ),
        set(),
    ),
    "unknown_call_and_process_mode": (
        (
            "import os\nfrom subprocess import run\n"
            "async def work(run, http, mode):\n    run('command')\n"
            "    http.get('resource')\n    os.spawnv(mode, 'command', [])\n"
        ),
        {"ASYNC220"},
    ),
    "explicit_nonblocking_wait": (
        (
            "from os import waitpid, WNOHANG\nimport os\nasync def wait_for_child(pid):\n"
            "    waitpid(pid, WNOHANG)\n    os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG)\n"
            "    os.waitpid(pid, 0)\n"
        ),
        {"ASYNC222"},
    ),
    "blocking_async_calls": (
        (
            "import time as clock\nimport io\nfrom pathlib import Path as FilePath\n"
            "from time import sleep as pause\n"
            "async def work():\n    café = open('data')\n    io.open('data')\n"
            "    FilePath('data').open()\n    clock.sleep(1)\n"
            "    def sync(default=pause(2)): pause(3)\n"
            "    return [clock.sleep(4) for _ in ()]\n"
        ),
        {"ASYNC230", "ASYNC251"},
    ),
    "async_call_controls": (
        (
            "import asyncio\nfrom time import sleep as pause\n"
            "def sync(): pause(1)\n"
            "async def work(open, unknown):\n    open('file')\n    unknown.open()\n"
            "    await asyncio.to_thread(pause, 2)\n    await asyncio.sleep(3)\n"
            "    pause(4)  # noqa: ASYNC251\n"
        ),
        set(),
    ),
    "discarded_trio_coroutines": (
        (
            "import trio\nfrom trio.lowlevel import checkpoint as point, checkpoint_if_cancelled\n"
            "async def work():\n    point()\n    checkpoint_if_cancelled()\n"
            "    trio.sleep(1)\n    await point()\n    await trio.sleep(2)\n"
        ),
        {"ASYNC105"},
    ),
    "consumed_trio_coroutine": (
        "import trio\nasync def work():\n    result = trio.sleep(1)\n    await result\n",
        {"ASYNC105"},
    ),
    "deferred_generator_call": (
        "import time\nasync def work():\n    return (time.sleep(1) for _ in ())\n",
        {"ASYNC251"},
    ),
    "async_stub.pyi": ("async def work() -> None: ...\n", set()),
}
_ASYNC_DIFFERENCES = {
    "consumed_trio_coroutine": {("ASYNC105", 3, 14)},
    "deferred_generator_call": {("ASYNC251", 3, 13)},
    "python_310_timeout": {("ASYNC100", 3, 5)},
    "unknown_call_and_process_mode": {("ASYNC220", 6, 5)},
    "explicit_nonblocking_wait": {("ASYNC222", 4, 5), ("ASYNC222", 5, 5)},
}
_ASYNC_ADDITIONS = {"float_zero_sleep": [("ASYNC115", 3, 11)]}
_ASYNC_TARGETS = {"python_310_timeout": "3.10"}

_WILDCARD = {
    "wildcard_reference": (
        "print(before)\nfrom sample import *\nknown = 3\n"
        "print(maybe, known)\n"
        "print(hidden)  # noqa: F405\n"
        "def nested(known):\n    return known, other\n",
        {"F405"},
    ),
    "wildcard_file_suppression": (
        "# ruff: noqa: F405\nfrom sample import *\nprint(maybe)\n",
        set(),
    ),
    "no_wildcard_import": ("from sample import named\nprint(maybe)\n", set()),
}
_FIXTURES = {
    "original_negative_control": (
        (
            "import pathlib\nimport pathlib\n\n\ndef example():\n"
            "    unused = 1\n    return missing\n\n\n"
            "def accepted_suppression():\n    return ignored_name  # noqa: F821\n"
        ),
        {"F401", "F811", "F821", "F841"},
    ),
    "used_and_exported": (
        (
            "from __future__ import annotations\n"
            "import json as json\nfrom pathlib import Path\nfrom os import getcwd\n"
            "__all__ = ('getcwd',)\n"
            "def load(path: 'Path'):\n"
            "    data = path.read_text()\n    return json.loads(data)\n"
        ),
        set(),
    ),
    "unicode_and_noqa": (
        (
            "def sample():\n"
            "    café = missing  # noqa: F841\n"
            "    return suppressed  # noqa\n"
        ),
        {"F821"},
    ),
    "wildcard_uncertainty": (
        "from dataclasses import *\nprint(maybe_present)\n",
        {"F403"},
    ),
    "literal_exports": (
        "from pathlib import Path\n__all__ = ['Path', 'Unknown']\n",
        {"F822"},
    ),
    "module_name_read_before_local_assignment": (
        "value = 42\ndef local():\n    print(value)\n    value = 1\n    return value\n",
        {"F823"},
    ),
    "module_name_rebound_before_local_read": (
        "value = 42\ndef local():\n    value = 1\n    return value\n",
        set(),
    ),
    "nonblank_trailing_whitespace": (
        "sample = 'text'  \n",
        {"W291"},
    ),
    "closure_and_comprehension": (
        (
            "def outer(items):\n    offset = 2\n"
            "    return [item + offset for item in items]\n"
        ),
        set(),
    ),
    "local_namespace_uncertainty": (
        "def outer():\n    result = 1\n    return locals()\n",
        set(),
    ),
    "python_312_generic_alias": (
        "type Pair[T] = tuple[T, T]\ndef keep(pair: Pair[int]):\n    return pair\n",
        set(),
    ),
    "functions_and_late_read": (
        "def café(): pass\nasync def café(): pass\nprint(café)\n",
        {"F811"},
    ),
    "classes_and_assignments": (
        "class Choice: pass\nChoice = 1\nclass Choice: pass\n",
        {"F811"},
    ),
    "read_before_replacement": (
        "def example(): pass\nexample()\ndef example(): pass\n",
        set(),
    ),
    "read_while_preparing_replacement": (
        "def example(): pass\nexample = example()\n"
        "def wrap(): pass\ndef wrap(default=wrap):\n    return default\n",
        set(),
    ),
    "definitions_exclusive_branches": (
        "if True:\n    def choice(): pass\nelse:\n    def choice(): pass\n",
        set(),
    ),
    "augmented_assignment_and_overload": (
        "from typing import overload\ncount = 1\ncount += 2\n"
        "@overload\ndef convert(value: int) -> str: ...\n"
        "@overload\ndef convert(value: str) -> int: ...\n"
        "def convert(value):\n    return value\n",
        set(),
    ),
    "qualified_noqa": (
        "class Shared: pass\nclass Shared: pass  # noqa: F811\n",
        set(),
    ),
    "file_noqa_selected": (
        "# ruff: noqa: F821\nimport os\nprint(undefined)\n"
        "# flake8: noqa: F841\ndef nested():\n    unused = 1\n",
        {"F401"},
    ),
    "file_noqa_all": ("import os\n# ruff: noqa\nprint(undefined)\n", set()),
    "file_noqa_boundaries": (
        "text = '# ruff: noqa'\nimport os  # ruff: noqa\n"
        "# ruff: noqa: f821\nprint(undefined)\n",
        {"F401", "F821"},
    ),
}
_IMPORT_CODES = ("F402", "F404", "F406", "F407")
_IMPORTS = {
    "guarded_loop_imports": (
        "if enabled:\n    import example as café\n    for café in values:\n        pass\n"
        "else:\n    import other\n    for other in values:\n        pass\n"
        "try:\n    import resource\nexcept ImportError:\n    import fallback\n"
        "    for fallback in values:\n        pass\n"
        "else:\n    for resource in values:\n        pass\n"
        "with context():\n    import local\n    for local in values:\n        pass\n"
        "match value:\n    case 1:\n        import matched\n        for matched in values:\n            pass\n",
        {"F402"}, False,
    ),
    "separate_loop_import_regions": (
        "if enabled:\n    import first\nelse:\n    for first in values:\n        pass\n"
        "if enabled:\n    import nested\n    if other:\n        for nested in values:\n            pass\n"
        "if enabled:\n    import later\nfor later in values:\n    pass\n"
        "try:\n    import resource\nfinally:\n    for resource in values:\n        pass\n"
        "for resource in values:\n    pass\n",
        set(), False,
    ),
    "directed_and_private_import_bindings": (
        "def global_import():\n    global shared\n    import a as shared\n"
        "    for shared in items:\n        pass\n"
        "def enclosing():\n    name = None\n    def nonlocal_import():\n        nonlocal name\n"
        "        from b import name\n        for name in items:\n            pass\n"
        "class Owner:\n    import module as __private\n    for __private in items:\n        pass\n"
        "    def method(self):\n        import __item\n        def inner():\n"
        "            for __item in items:\n                pass\n",
        {"F402"}, False,
    ),
    "directives_and_private_scope_boundaries": (
        "import module as shared\ndef global_target():\n    global shared\n"
        "    for shared in items:\n        pass\n"
        "class Owner:\n    import module as __private\n"
        "    def method(self):\n        for __private in items:\n            pass\n",
        set(), False,
    ),
    "continued_wildcard_suppression": (
        "def sample():\n"
        "    from package \\\n        import *  # noqa: F406\n",
        set(), True,
    ),
    "future_alias_suppression": (
        "from __future__ import (\n    unknown,  # noqa: F407\n    other,\n)\n",
        {"F407"}, True,
    ),
    "future_preamble": (
        '"""Docstring."""\nfrom __future__ import annotations\n'
        'from __future__ import division as divide\n',
        set(), False,
    ),
    "future_import_placement": (
        '"""Docstring."""\n"""Second string."""\n'
        'from __future__ import annotations\n'
        'if condition:\n    from __future__ import division\n'
        'class Sample:\n    from __future__ import print_function\n',
        {"F404"}, True,
    ),
    "nested_wildcard_imports": (
        'def f():\n    from library import *\n'
        'class Sample:\n    from .library import *\n'
        'async def producer():\n    from more import *\n',
        {"F406"}, True,
    ),
    "module_wildcard_imports": (
        'from library import *\nif condition:\n    from another import *\n',
        set(), False,
    ),
    "future_features": (
        'from __future__ import (\n'
        '    annotations, café as alias, missing, division,\n'
        ')\n',
        {"F407"}, True,
    ),
    "nested_future_wildcard": (
        'def f():\n    from __future__ import *\n',
        {"F404", "F406", "F407"}, True,
    ),
    "future_feature_suppression": (
        '# ruff: noqa: F407\nfrom __future__ import unknown\n',
        set(), True,
    ),
    "future_suppression_keeps_compiler_failure": (
        'def sample():\n    from __future__ import annotations  # noqa: F404\n',
        set(), True,
    ),
}
_STATEMENT_CODES = (
    "E402", "E701", "E702", "E703", "E722", "E731", "F402", "F501", "F521", "F541", "F601", "F602", "F631", "F632", "F634", "F842", "F901",
)
_STATEMENTS = {
    "loop_import_shadowing": (
        "from sample import café\n"
        "for head, *café in items:\n    pass\n"
        "from sample import nested  # noqa: E402\n"
        "def consumer():\n    for nested in items:\n        pass\n"
        "async def async_consumer():\n    import sample as alias\n"
        "    async for alias in items:\n        pass\n",
        {"F402"},
    ),
    "loop_import_shadowing_boundaries": (
        "import sample as name\n"
        "observed = [name for name in items]\n"
        "name = 0\nfor name in items:\n    pass\n"
        "for later in items:\n    pass\nimport later  # noqa: E402\n"
        "def consumer():\n    global later\n    for later in items:\n        pass\n"
        "class Sample:\n    import member\n"
        "    def method(self):\n        for member in items:\n            pass\n"
        "import hidden  # noqa: E402\nfor hidden in items:  # noqa: F402\n    pass\n",
        set(),
    ),
    "module_import_placement": (
        '"""A module docstring."""\n__version__ = "1.0"\n'
        "import os as operating\nfrom sys import path as search_path\n"
        'search_path.insert(0, "src")\noperating.environ["MODE"] = "test"\n'
        "import package\nif allowed:\n    import conditional\n"
        "print(package)\nimport later\nfrom other import (\n    some_name,\n)\n"
        "import ignored  # noqa: E402\n",
        {"E402"},
    ),
    "module_import_placement_boundaries": (
        "import sys\n"
        "sys.path.copy()\nimport after_read\n"
        "def function():\n    import inside_function\n",
        {"E402"},
    ),
    "inline_suites": (
        'if café: print(café)\nelif other: pass\nelse: (finish())\n'
        'for value in items: print(value)\nelse: pass\n'
        'try: call()\nexcept LookupError: pass\nfinally: finish()\n'
        'match value:\n    case 1: pass\n'
        'class Example: attr = 1\n',
        {"E701"},
    ),
    "inline_suite_boundaries": (
        "def stub(): ...\nasync def task(): pass\nclass Empty: ...\n"
        "if (lambda value: value)(1):\n    finish()\n"
        "if ready: finish()  # noqa: E701\n"
        "value: int = 0\n",
        set(),
    ),
    "statement_separators": (
        'café = ";"; next_value = 2; final = 3;\nprint(café);  # trailing\n',
        {"E702", "E703"},
    ),
    "continued_statement": ("first = 1; \\\n    second = 2\n", {"E702"}),
    "trailing_semicolon_boundaries": (
        'semi = ";";  # noqa: E703\r\n'
        'if semi: print(semi);\r\n'
        'value = (\r\n    ";"\r\n);',
        {"E701", "E703"},
    ),
    "trailing_semicolon_file_suppression": (
        '# ruff: noqa: E703\nleft = 1; right = 2;\n',
        {"E702"},
    ),
    "bare_except": (
        "def guarded():\n    try:\n        check()\n    except:\n        recover()\n"
        "    try:\n        check()\n    except LookupError:\n        recover()\n",
        {"E722"},
    ),
    "bare_except_suppressions": (
        "try:\n    check()\nexcept:  # noqa: E722\n    recover()\n"
        "try:\n    check()\nexcept* LookupError:\n    recover()\n",
        set(),
    ),
    "lambda_assignment": (
        "def factory():\n    f = lambda: 2\n    g: object = lambda: 3\n    return f, g\n",
        {"E731"},
    ),
    "lambda_expressions": (
        "pairs = [lambda: 1]\na = b = lambda: 2\nbox.callback = lambda: 3\n"
        "left, right = (lambda: 4), (lambda: 5)\n",
        set(),
    ),
    "percent_format_syntax": (
        "print('café', '%' % value, ('%' '10') % operand)\n"
        "data = '%(a(b)c)' % operand\n"
        "data = '%(unclosed' % calculate()\n"
        "data = '%.*' % operand\n"
        "data = '%2147483648s' % operand\n"
        "data = '%.2147483648s' % operand\n",
        {"F501"},
    ),
    "percent_format_syntax_boundaries": (
        "data = '%% %*.*f %(a(b)c)s' % operand\n"
        "data = '%Q' % operand\n"
        "data = '%2147483647s' % operand\n"
        "data = '%000000000000000000000000001s' % operand\n"
        "data = '%' 's' % operand\n"
        "data = b'%' % operand\n"
        "data = f'%{value}' % operand\n"
        "data = dynamic % operand\n"
        "data %= operand\n"
        "data = '%' % operand  # noqa: F501\n",
        set(),
    ),
    "brace_format_syntax": (
        "print('café', '{'.format(argument), ('value ' '}').format())\n"
        "data = '{0[]}'.format(argument)\n"
        "data = '{0[x]more}'.format(argument)\n"
        "data = '{0..item}'.format(argument)\n"
        "data = '{0!extra}'.format(argument)\n"
        "data = '{0:{1:{2}}}'.format(argument, width, precision)\n",
        {"F521"},
    ),
    "brace_format_syntax_boundaries": (
        "data = '{{escaped}} {0[clé]}'.format(argument)\n"
        "data = '{value:{width}.{precision}f}'.format(**arguments)\n"
        "data = '{0!r}'.format(argument)\n"
        "data = '{} {0}'.format(argument)\n"
        "data = '{'.format_map(arguments)\n"
        "data = b'{'.format(argument)\n"
        "data = dynamic.format(argument)\n"
        "data = '{'.format(argument)  # noqa: F521\n",
        set(),
    ),
    "fstrings_without_placeholders": (
        'result = f"café"\n'
        'result = "prefix" rf"raw" f"{{escaped}}"\n'
        'result = f"{f\'inner\'}"\n'
        'result = f"""multiline\ntext"""\n',
        {"F541"},
    ),
    "fstrings_with_placeholders": (
        'result = f"prefix" f"{value}" f"suffix"\n'
        'result = f"{value:.2f}"\n'
        'result = f"{value:{width}}"\n'
        'result = f"omitted"  # noqa: F541\n',
        set(),
    ),
    "repeated_dictionary_names": (
        "{café: left(), café: right(), **rest, (café): end()}\n"
        "{repeat: 1, repeat: 1}\n"
        "{outer: {inner: 1, inner: 2}, outer: 3}\n",
        {"F602"},
    ),
    "repeated_dictionary_name_boundaries": (
        '{"key": 1, "other": 2, (key,): 3, (other,): 4}\n'
        "{obj.key: 1, obj.key: 2, separate: 3}\n"
        "{suppress: 1, suppress: 2}  # noqa: F602\n",
        set(),
    ),
    "repeated_dictionary_literals": (
        '{"café": 1, ("café"): 2, **extra, "café" "": 3}\n'
        '{True: 1, 1: 2, 1.0: 3, 1+0j: 4}\n'
        '{("x", -1): 1, ("x", -1): 2, b"b": 3, b"b": 4}\n'
        '{None: 1, None: 2, (): 3, (): 4, ...: 5, ...: 6}\n',
        {"F601"},
    ),
    "repeated_dictionary_literal_boundaries": (
        '{"key": 1, f"{value}": 2, dynamic(): 3, dynamic(): 4}\n'
        '{[0]: 1, [0]: 2, True: 3, "1": 4}\n'
        '{(0, 1): 1, (0, 1): 2}  # noqa: F601\n',
        set(),
    ),
    "tuple_conditions": (
        'if ready: assert ("café", False), "message"\n'
        'assert (*items,)\nassert (\n    False,\n)\n'
        'if ((False,)):\n    pass\nelif (*items,):\n    pass\n'
        'if (\n    False,\n):\n    pass\n',
        {"E701", "F631", "F634"},
    ),
    "tuple_condition_boundaries": (
        'assert ()\nassert (False)\nassert (False,) == value\n'
        'if ():\n    pass\nif (False,)[0]:\n    pass\n'
        'while (False,):\n    break\nanswer = 1 if (False,) else 2\n'
        'answers = [item for item in items if (False,)]\n',
        set(),
    ),
    "tuple_condition_suppressions": (
        '# ruff: noqa: F634\n'
        'if (False,):\n    assert (False,)  # noqa: F631\n'
        'assert (  # noqa: F631\n    False,\n)\n',
        set(),
    ),
    "literal_identity": (
        'résultat = "é" is value\n'
        'value is not b"bytes"\nvalue is 1.5\n1j is value\n'
        'None is [other]\nvalue is {*items}\nvalue is {**mapping}\n'
        'value is [entry for entry in items]\nvalue is {entry for entry in items}\n'
        'value is {entry: None for entry in items}\n'
        'value is (None, (1, ...))\nvalue is ()\n'
        '1 is value is not 2 == 3 is 4\n',
        {"F632"},
    ),
    "literal_identity_boundaries": (
        'value is None\nvalue is True\nvalue is False\nvalue is ...\n'
        'value is sentinel\nvalue is -1\nvalue is (1, sentinel)\n'
        'value is ([1],)\nvalue is (*items,)\nvalue is f"{text}"\n'
        'value is (entry for entry in items)\nvalue == []\n',
        set(),
    ),
    "literal_identity_suppressions": (
        'result = value is 1 is not 2  # noqa: F632\n'
        'if value is None:\n    other = value is []  # noqa\n',
        set(),
    ),
    "raise_not_implemented": (
        'raise NotImplemented\nraise ((NotImplemented)) from cause\n'
        'raise (NotImplemented)("café")\n'
        'def method(café, NotImplemented): raise NotImplemented("message") from café\n',
        {"F901"},
    ),
    "raise_not_implemented_boundaries": (
        'import builtins\nfrom builtins import NotImplemented as sentinel\n'
        'raise\nraise builtins.NotImplemented\nraise sentinel("message")\n'
        'raise NotImplementedError from NotImplemented\nraise make(NotImplemented)\n'
        'raise NotImplemented()()\n',
        set(),
    ),
    "raise_not_implemented_codes": (
        '# ruff: noqa: F901\nraise NotImplemented\n',
        set(),
    ),
    "unused_annotations": (
        "def sample(flag):\n"
        "    café: int\n    café: str\n"
        "    if flag:\n        conditional: int\n"
        "    _ignored: int\n    inline: int  # noqa: F842\n"
        "    later: int\n    later = 1\n"
        "    assigned: int = 2\n"
        "    captured: int\n"
        "    def read():\n        return captured\n"
        "    return later, assigned, read\n",
        {"F842"},
    ),
    "annotation_scope_and_file_suppression": (
        "# ruff: noqa: F842\n"
        "module: int\nclass Data:\n    field: int\n"
        "    async def read(self, parameter):\n"
        "        parameter: int\n        suppressed: int\n",
        set(),
    ),
    "statement_suppressions": (
        "a = 1; b = 2  # noqa: E702\n"
        "f = lambda: 1  # noqa\n"
        "g = lambda: 2  # noqa: E702\n"
        "raise NotImplemented  # noqa: F901\n",
        {"E731"},
    ),
}


_STATEMENT_BOUNDARY_CODES = ("F621", "F622", "F633", "F701", "F702", "F704", "F706", "F707")
_STATEMENT_BOUNDARIES = {
    "multiple_stars_in_assignment": (
        "café, *before, *after = items\n",
        {"F622"}, True,
    ),
    "multiple_stars_in_nested_loop_target": (
        "for first, [*before, *after] in items:\n    pass\n",
        {"F622"}, True,
    ),
    "starred_targets_in_separate_containers": (
        "first, (*middle, last), *rest = values\n"
        "[*only] = values\n"
        "items = (*left, *right)\n"
        "for (first, *rest), *whole in groups:\n    pass\n",
        set(),
    ),
    "suppressed_multiple_stars": (
        "[*first, *last] = values  # noqa: F622\n",
        set(), True,
    ),
    "control_transfer_scope_boundaries": (
        "break\ncontinue\n"
        "class Record:\n    café = (yield 1)\n    return 1\n"
        "for item in items:\n    def invalid():\n        break\n"
        "    class Inner:\n        continue\nelse:\n    continue\n"
        "await job\nreturn value  # noqa: F706\n",
        {"F701", "F702", "F704", "F706"}, True,
    ),
    "valid_control_transfer_scopes": (
        "def generator(items):\n"
        "    while ready:\n        for item in items:\n            yield item\n"
        "        else:\n            continue\n"
        "        break\n    return\n"
        "async def consume(items):\n"
        "    async for item in items:\n        await send(item)\n"
        "    else:\n        return\n"
        "pump = lambda: (yield 'ready')\n",
        set(),
    ),
    "bare_except_order": (
        "try:\n    work()\nexcept:\n    recover()\nexcept ValueError:\n    pass\n",
        {"F707"}, True,
    ),
    "bare_except_is_final": (
        "try:\n    work()\nexcept ValueError:\n    pass\nexcept:\n    recover()\n",
        set(),
    ),
    "invalid_builtin_print_redirection": (
        "import builtins as standard\nfrom builtins import print as emit\n"
        "print >> destination, value\n"
        "café = (standard.print >> destination)\n"
        "def report():\n    return emit >> destination\n"
        "print >> destination  # noqa: F633\n",
        {"F633"},
    ),
    "valid_shift_targets_and_print_calls": (
        "from custom import print\n"
        "print >> stream\n"
        "def formatter(emit):\n    return emit >> stream\n"
        "def write():\n    import builtins\n    builtins.print(value, file=out)\n"
        "result = bits >> shift\n",
        set(),
    ),
}


_FORMAT_CODES = (*(f"F{code}" for code in range(501, 510)), "F521", "F522", "F523", "F524", "F525")
_FORMATS = {
    "percent_format_arguments": (
        "print('café', '%(name)s' % (name,))\n"
        "data = '%s %s' % {'name': value}\n"
        "data = '%(name)s' % {'extra': value}\n"
        "data = '%(name)*s' % {'name': value}\n"
        "data = '%*.*f' % (3, value)\n"
        "data = '%Q' % value\n"
        "data = '%s' % ()  # noqa: F507\n",
        {"F502", "F503", "F504", "F505", "F506", "F507", "F508", "F509"},
    ),
    "percent_format_arguments_boundaries": (
        "data = '%s' % [left, right]\n"
        "data = '%s' % {'name': value}\n"
        "data = '%(a(b)c)s' % {'a(b)c': value}\n"
        "data = '%% %*.*f' % (width, precision, value)\n"
        "data = '%s %s' % (*unknown,)\n"
        "data = '%(name)s' % {**unknown}\n"
        "data = '%s' % unknown\n"
        "data = b'%s' % ()\n"
        "data = '%Q' % value  # noqa: F509\n",
        set(),
    ),
    "brace_format_arguments": (
        "print('café', '{0} {name}'.format(value, unused, other=1))\n"
        "data = '{0:{width}.{precision}f}'.format(value, width=width)\n"
        "data = '{1}'.format(value)\n"
        "data = '{0:{}}'.format(*args, **kwargs)\n"
        "data = '{name}'.format(value, **kwargs)\n"
        "data = '{0}'.format(value, other, *args)\n",
        {"F522", "F523", "F524", "F525"},
    ),
    "brace_format_arguments_boundaries": (
        "data = '{{escaped}} {0[clé]}'.format(value)\n"
        "data = '{0:{width}.{precision}f}'.format(value, width=width, precision=precision)\n"
        "data = '{:>{}}'.format(value, width)\n"
        "data = '{0} {0}'.format(value)\n"
        "data = '{0} {name}'.format(*args, **kwargs)\n"
        "data = '{name}'.format_map(other)\n"
        "data = '{name}'.format()  # noqa: F524\n"
        "data = dynamic.format(extra)\n",
        set(),
    ),
}


def _run(command, cwd):
    result = subprocess.run(
        command, cwd=cwd, capture_output=True, check=False, timeout=30
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(result.stderr.decode("utf-8", "replace"))
    return result.returncode, json.loads(result.stdout)


def qualify_discovery(ruff):
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        ignored = root / "src" / "generated"
        ignored.mkdir(parents=True)
        for name in ("src/keep.py", "src/generated/build.py", "src/skip.py", "src/keep.pyi"):
            (root / name).write_text("pass\n", encoding="utf-8")
        (root / ".gitignore").write_text("skip.py\n*.pyi\n", encoding="utf-8")
        (root / "src" / ".gitignore").write_text("!keep.pyi\n", encoding="utf-8")
        config = root / "pyproject.toml"
        config.write_text(
            '[tool.ruff]\nextend-exclude = ["generated"]\n'
            '[tool.peaches]\nsource-roots = ["src"]\n'
            'exclude = ["generated"]\nrespect-gitignore = true\n',
            encoding="utf-8",
        )
        for arguments, force, expected in (
            (["src"], False, {"src/keep.py", "src/keep.pyi"}),
            (["src", "src/skip.py", "src/generated/build.py"], False,
             {"src/keep.py", "src/keep.pyi", "src/skip.py", "src/generated/build.py"}),
            (["src", "src/skip.py", "src/generated/build.py"], True,
             {"src/keep.py", "src/keep.pyi", "src/skip.py"}),
        ):
            command = [ruff, "check", "--show-files", "--no-cache"]
            if force:
                with config.open("a", encoding="utf-8") as stream:
                    stream.write("force-exclude = true\n")
                command.append("--force-exclude")
            output = subprocess.check_output([*command, *arguments], cwd=root, text=True, timeout=30)
            reference = {Path(path).relative_to(root).as_posix() for path in output.splitlines()}
            status, report = _run(
                [sys.executable, "-I", "-m", "peaches", "lint", "--json", *arguments], root
            )
            actual = {(root / row["path"]).relative_to(root).as_posix() for row in report["files"]}
            if status or reference != expected or actual != reference:
                raise SystemExit(f"{arguments}, force={force}: Ruff {reference}, Peaches {actual}")
        print("Ruff discovery matched recursive, explicit, and forced selections")


def binding_evidence(path: Path, codes: list[str]) -> dict:
    """Validate that admission requests cite measured binding behavior."""
    ledger = json.loads(path.read_bytes())
    if ledger.get("schema") != 1 or ledger.get("reference") != "ruff 0.17.6":
        raise ValueError("Expected the schema-1 evidence ledger with Ruff 0.17.6")
    records = ledger["rules"]
    if not codes or len(set(codes)) != len(codes):
        raise ValueError("Expected at least one distinct rule for admission")
    for code in codes:
        if code not in _BINDING_CODES or code not in records:
            raise ValueError(f"No binding evidence for {code}")
        record = records[code]
        for field, defective in (("defects", True), ("passing", False)):
            fixtures = record.get(field)
            if not isinstance(fixtures, list) or not fixtures:
                raise ValueError(f"{code}: missing {field} fixtures")
            for fixture in fixtures:
                if fixture not in _BINDINGS or (code in _BINDINGS[fixture][1]) != defective:
                    raise ValueError(f"{code}: invalid {field} fixture {fixture!r}")
                if fixtures.count(fixture) != 1:
                    raise ValueError(f"{code}: duplicate {field} fixture {fixture!r}")
                if any(item[0] == code for item in _BINDING_DIFFERENCES.get(fixture, ())):
                    raise ValueError(f"{code}: intentional difference cannot serve as a parity fixture")
        observed_differences = {
            fixture for fixture, items in _BINDING_DIFFERENCES.items() if any(item[0] == code for item in items)
        }
        if set(record["differences"]) != observed_differences:
            raise ValueError(f"{code}: undocumented measured differences")
        for field in ("scope", "boundary"):
            if not isinstance(record.get(field), str) or not record[field].strip():
                raise ValueError(f"{code}: missing {field}")
    return {**ledger, "rules": {code: records[code] for code in sorted(codes)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ruff", default="ruff")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--statements", action="store_true", help="Compare opt-in statement rules")
    mode.add_argument("--discovery", action="store_true", help="Compare source selection")
    mode.add_argument("--imports", action="store_true", help="Compare import correctness and recovery")
    mode.add_argument("--import-sorting-evidence", action="store_true", help="Emit measured import order evidence as JSON")
    mode.add_argument("--modernization-evidence", action="store_true", help="Emit measured modernization and stub evidence")
    mode.add_argument("--statement-boundaries", action="store_true", help="Compare compiler-invalid statements")
    mode.add_argument("--formats", action="store_true", help="Compare literal format strings")
    mode.add_argument("--wildcard", action="store_true", help="Compare wildcard references")
    mode.add_argument("--bindings", action="store_true", help="Compare binding boundaries")
    mode.add_argument("--bugbear", action="store_true", help="Compare selected Bugbear rules")
    mode.add_argument("--bugbear-evidence", action="store_true", help="Emit measured Bugbear evidence as JSON")
    mode.add_argument("--simplification-evidence", action="store_true", help="Emit measured simplification evidence as JSON")
    mode.add_argument("--security", action="store_true", help="Compare broad exception handling")
    mode.add_argument("--security-evidence", action="store_true", help="Emit measured security evidence as JSON")
    mode.add_argument("--async-calls", action="store_true", help="Compare selected async call diagnostics")
    mode.add_argument("--async-evidence", action="store_true", help="Emit the measured async rule evidence as JSON")
    parser.add_argument("--admit", action="append", metavar="CODE", help="Require bounded binding evidence for a rule")
    parser.add_argument(
        "--ledger", type=Path,
        default=Path(__file__).resolve().parents[1] / "docs" / "core-v2-binding-evidence.json",
    )
    args = parser.parse_args()
    evidence = None
    async_checks = args.async_calls or args.async_evidence
    bugbear_checks = args.bugbear or args.bugbear_evidence
    security_checks = args.security or args.security_evidence
    family_evidence = any((
        args.async_evidence, args.bugbear_evidence, args.simplification_evidence,
        args.security_evidence, args.import_sorting_evidence, args.modernization_evidence,
    ))
    if (family_evidence or bugbear_checks or security_checks or async_checks) and subprocess.check_output([args.ruff, "--version"], text=True).strip() != "ruff 0.17.6":
        parser.error("Expected ruff 0.17.6")
    if args.admit:
        if not args.bindings:
            parser.error("--admit requires --bindings")
        try:
            evidence = binding_evidence(args.ledger, args.admit)
        except (OSError, KeyError, TypeError, ValueError) as error:
            parser.error(str(error))
        if subprocess.check_output([args.ruff, "--version"], text=True).strip() != evidence["reference"]:
            parser.error(f"Expected {evidence['reference']}")
    if args.discovery:
        qualify_discovery(args.ruff)
        return
    results = {}
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        if args.wildcard:
            codes, fixtures = ("F405",), _WILDCARD
        elif args.bindings:
            codes, fixtures = _BINDING_CODES, _BINDINGS
        elif bugbear_checks:
            codes, fixtures = _BUGBEAR_CODES, _BUGBEAR
        elif args.simplification_evidence:
            codes, fixtures = _SIMPLIFICATION_CODES, _SIMPLIFICATION
        elif security_checks:
            codes, fixtures = _SECURITY_CODES, _SECURITY
        elif args.import_sorting_evidence:
            codes, fixtures = ("I001",), _SORT_IMPORTS
            (root / "local_fixture.pyi").write_bytes(b"")
            (root / "local_namespace").mkdir()
            (root / "local_namespace/member.py").write_bytes(b"")
        elif args.modernization_evidence:
            codes, fixtures = ("PYI001", "UP017", "UP019"), _MODERNIZATION
        elif async_checks:
            codes, fixtures = _ASYNC_CODES, _ASYNC
        elif args.statement_boundaries:
            codes, fixtures = _STATEMENT_BOUNDARY_CODES, _STATEMENT_BOUNDARIES
        elif args.formats:
            codes, fixtures = _FORMAT_CODES, _FORMATS
        elif args.imports:
            codes, fixtures = _IMPORT_CODES, _IMPORTS
        else:
            codes, fixtures = (_STATEMENT_CODES, _STATEMENTS) if args.statements else (_CODES, _FIXTURES)
        settings = (
            f"select = {json.dumps(codes)}"
            if fixtures is not _FIXTURES else 'profile = "wispsy-core-v1"'
        )
        (root / "pyproject.toml").write_text(f"[tool.peaches.lint]\n{settings}\n", encoding="utf-8")
        for name, fixture in fixtures.items():
            source, expected_codes, *compiler_error = fixture
            expect_compiler_error = bool(compiler_error and compiler_error[0])
            path = root / (name if name.endswith(".pyi") else f"{name}.py")
            path.write_bytes(source.encode("utf-8"))
            target = _ASYNC_TARGETS.get(name, "3.12") if async_checks else "3.12"
            if args.modernization_evidence:
                target = "3.10" if name == "utc_before_python_311" else "3.11"
            ruff_status, reference = _run(
                [
                    args.ruff,
                    "check",
                    "--isolated",
                    "--no-cache",
                    "--select",
                    ",".join(codes),
                    "--target-version",
                    "py" + target.replace(".", ""),
                    "--output-format",
                    "json",
                    *(["--config", 'src = ["."]'] if args.import_sorting_evidence else ()),
                    path.name,
                ],
                root,
            )
            peach_status, report = _run(
                [
                    sys.executable,
                    "-I",
                    "-m",
                    "peaches",
                    "lint",
                    path.name,
                    "--json",
                    "--target-version",
                    target,
                ],
                root,
            )
            expected = sorted(
                (item["code"], item["location"]["row"], item["location"]["column"])
                for item in reference
            )
            files = report["files"]
            if (
                len(files) != 1
                or Path(files[0]["path"]).name != path.name
                or any(Path(item["filename"]).name != path.name for item in reference)
            ):
                raise SystemExit(f"{name}: diagnostic file identity differs")
            actual = []
            lines = source.splitlines()
            diagnostics = files[0]["diagnostics"]
            compiler_findings = [item for item in diagnostics if item["code"] == "PY001"]
            if len(compiler_findings) != int(expect_compiler_error):
                raise SystemExit(f"{name}: unexpected compiler findings {compiler_findings}")
            for item in diagnostics:
                if item["code"] == "PY001":
                    continue
                position = item["span"]["start"]
                row = position["line"]
                column = (
                    len(lines[row - 1].encode()[: position["byte_column"]].decode()) + 1
                )
                code = "W291" if item["code"] == "PCH001" else item["code"]
                actual.append((code, row, column))
            if async_checks:
                differences, additions_by_fixture = _ASYNC_DIFFERENCES, _ASYNC_ADDITIONS
            elif bugbear_checks:
                differences, additions_by_fixture = _BUGBEAR_DIFFERENCES, _BUGBEAR_ADDITIONS
            elif args.simplification_evidence:
                differences, additions_by_fixture = _SIMPLIFICATION_DIFFERENCES, {}
            elif security_checks:
                differences, additions_by_fixture = _SECURITY_DIFFERENCES, {}
            elif args.import_sorting_evidence:
                differences, additions_by_fixture = _SORT_IMPORTS_DIFFERENCES, {}
            else:
                differences, additions_by_fixture = _BINDING_DIFFERENCES, {}
            difference = differences.get(name, set())
            additions = additions_by_fixture.get(name, [])
            compared = sorted([item for item in expected if item not in difference] + additions)
            if (
                sorted(actual) != compared
                or not difference.issubset(expected)
                or peach_status != int(expect_compiler_error or bool(compared))
                or ruff_status != int(bool(expected))
                or {code for code, _, _ in expected} != expected_codes
            ):
                raise SystemExit(
                    f"{name}: Ruff {expected} ({ruff_status}), Peaches {actual} ({peach_status})"
                )
            results[name] = {
                "ruff": expected, "peaches": sorted(actual),
                "ruff_exit": ruff_status, "peaches_exit": peach_status,
            }
            if family_evidence:
                results[name]["target_version"] = target
            if evidence is not None or family_evidence:
                continue
            if difference or additions:
                print(f"{name}: Ruff-only {sorted(difference)}, Peaches-only {additions}, exits {ruff_status}/{peach_status}")
            else:
                print(f"{name}: matched {len(expected)} diagnostics, status {ruff_status}")

    if evidence is not None:
        print(json.dumps({**evidence, "results": results}, indent=2, sort_keys=True))
    if family_evidence:
        matched = {
            code for result in results.values()
            for code, _, _ in set(result["ruff"]) & set(result["peaches"])
        }
        if matched != set(codes):
            raise SystemExit(f"Rules without a shared positive fixture: {sorted(set(codes) - matched)}")
        print(json.dumps({"schema": 1, "reference": "ruff 0.17.6", "rules": sorted(matched),
                          "results": results}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
