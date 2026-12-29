import tempfile
import unittest
from pathlib import Path

from peaches import lint
from peaches.async_rules import ASYNC_RULES


class AsyncRuleTests(unittest.TestCase):
    def findings(self, source, *, feature_version=None):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "sample.py"
            path.write_bytes(source.encode("utf-8"))
            file, = lint(path, isolated=True, rules=ASYNC_RULES, feature_version=feature_version).files
        return [(item.code, item.span.start.line, item.edits) for item in file.diagnostics]

    def test_timeout_requires_a_checkpoint_in_the_same_execution_context(self):
        source = (
            "from asyncio import timeout as deadline\n"
            "from trio import move_on_after as limited\n"
            "async def task():\n"
            "    async with deadline(1):\n"
            "        pass\n"
            "    with limited(1):\n"
            "        async def later(): await checkpoint()\n"
            "    with limited(1):\n"
            "        [item async for item in source()]\n"
            "    with limited(1), await manager(): pass\n"
            "    async with deadline(1), other_manager(): pass\n"
            "    with limited(1):\n"
            "        yield 1\n"
            "async def unknown(limited):\n"
            "    with limited(1): pass\n"
        )
        self.assertEqual(self.findings(source, feature_version=11), [("ASYNC100", 4, ()), ("ASYNC100", 6, ())])
        self.assertEqual(self.findings(source, feature_version=10), [("ASYNC100", 6, ())])

    def test_literal_sleep_checks_only_handle_resolved_trio_and_anyio_delays(self):
        self.assertEqual(self.findings(
            "import asyncio\n"
            "from anyio import sleep as pause\n"
            "import trio\n"
            "async def task(delay):\n"
            "    await pause(delay=0)\n"
            "    await trio.sleep(0.0)\n"
            "    await trio.sleep(86_400.01)\n"
            "    await pause(delay=86_401)\n"
            "    await pause(86_400)\n"
            "    await pause(1e999)\n"
            "    await pause(False)\n"
            "    await pause(delay)\n"
            "    await pause(**options)\n"
            "    await asyncio.sleep(0)\n"
            "async def shadowed(pause): await pause(0)\n"
        ), [("ASYNC115", 5, ()), ("ASYNC115", 6, ()), ("ASYNC116", 7, ()), ("ASYNC116", 8, ())])

    def test_blocking_http_requires_known_calls_inside_async_execution(self):
        self.assertEqual(self.findings(
            "import asyncio\n"
            "import urllib.request\n"
            "from urllib.request import urlopen as fetch\n"
            "import httpx as client\n"
            "async def load(url, connection):\n"
            "    urllib.request.urlopen(url)\n"
            "    fetch(url)\n"
            "    client.get(url)\n"
            "    connection.get(url)\n"
            "    await asyncio.to_thread(fetch, url)\n"
            "    def sync(): fetch(url)\n"
            "async def other(fetch): fetch('resource')\n"
            "async def aliased(url):\n"
            "    import urllib.request as urllib\n"
            "    urllib.urlopen(url)\n"
            "    urllib.request.urlopen(url)\n"
        ), [("ASYNC210", line, ()) for line in (6, 7, 8, 15)])

    def test_process_calls_distinguish_async_or_unknown_apis(self):
        self.assertEqual(self.findings(
            "import asyncio\n"
            "import os as process\n"
            "import subprocess as sub\n"
            "from os import waitpid as wait_for_child\n"
            "async def build(command, child, unknown):\n"
            "    sub.Popen(command)\n"
            "    sub.run(command)\n"
            "    wait_for_child(child, 0)\n"
            "    process.wait()\n"
            "    await asyncio.to_thread(sub.run, command)\n"
            "    await asyncio.create_subprocess_exec(command)\n"
            "    unknown.wait()\n"
            "    process.spawnv(mode, command, [])\n"
            "    def sync(): sub.run(command)\n"
        ), [("ASYNC220", 6, ()), ("ASYNC221", 7, ()), ("ASYNC222", 8, ()), ("ASYNC222", 9, ())])

    def test_explicit_nonblocking_wait_flags(self):
        self.assertEqual(self.findings(
            "from os import waitpid, WNOHANG as no_wait\n"
            "import os\n"
            "async def wait_for_child(pid, flags):\n"
            "    waitpid(pid, no_wait)\n"
            "    os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG)\n"
            "    os.waitpid(pid, os.WNOHANG & flags)\n"
            "    os.wait3(flags)\n"
            "    os.waitpid(pid, 0)\n"
            "async def shadowed(pid, no_wait): waitpid(pid, no_wait)\n"
        ), [("ASYNC222", line, ()) for line in (6, 7, 8, 9)])

    def test_sleep_follows_the_call_evaluation_context(self):
        self.assertEqual(self.findings(
            "import time as clock\n"
            "from time import sleep as pause\n"
            "def outside(): clock.sleep(0)\n"
            "async def run(ignored=clock.sleep(0)):\n"
            "    clock.sleep(1)\n"
            "    def sync(value=clock.sleep(2)): pause(3)\n"
            "    fn = lambda value=pause(4): clock.sleep(5)\n"
            "    eager = [pause(6) for x in ()]\n"
            "    later = (pause(7) for x in iter(clock.sleep(8)))\n"
            "    class ClassBody:\n"
            "        pause(9)\n"
            "        def method(self): pause(10)\n"
            "    async def nested():\n"
            "        pause(11)\n"
            "    pause(12)  # noqa: ASYNC251\n"
        ), [("ASYNC251", line, ()) for line in (5, 6, 7, 8, 9, 14)])

    def test_does_not_guess_conditional_imports_or_rebound_callables(self):
        self.assertEqual(self.findings(
            "from time import sleep as pause\n"
            "import asyncio\n"
            "if enabled:\n"
            "    import time as clock\n"
            "async def run(pause):\n"
            "    pause(1)\n"
            "    clock.sleep(2)\n"
            "    await asyncio.to_thread(pause, 3)\n"
            "    await asyncio.sleep(4)\n"
        ), [])

    def test_open_requires_a_resolved_file_api(self):
        self.assertEqual(self.findings(
            "import asyncio\n"
            "import io as file_api\n"
            "from builtins import open as raw_open\n"
            "from pathlib import Path as FilePath\n"
            "async def read(path, opener, connection):\n"
            "    with open(path): pass\n"
            "    file_api.open(path)\n"
            "    raw_open(path)\n"
            "    FilePath(path).open()\n"
            "    connection.open()\n"
            "    opener(path)\n"
            "    await asyncio.to_thread(open, path)\n"
            "    def sync(): return open(path)\n"
            "async def shadowed(open): return open('file')\n"
        ), [("ASYNC230", line, ()) for line in (6, 7, 8, 9)])

    def test_trio_calls_only_report_discarded_results(self):
        self.assertEqual(self.findings(
            "import trio as tasks\n"
            "from trio.lowlevel import checkpoint as point, checkpoint_if_cancelled\n"
            "from trio.lowlevel import cancel_shielded_checkpoint\n"
            "async def run():\n"
            "    tasks.sleep(1)\n"
            "    tasks.sleep_forever()\n"
            "    point()\n"
            "    checkpoint_if_cancelled()\n"
            "    cancel_shielded_checkpoint()\n"
            "    await point()\n"
            "    later = tasks.sleep(2)\n"
            "    await later\n"
            "    return tasks.sleep(3)\n"
            "async def shadowed(point): point()\n"
        ), [("ASYNC105", line, ()) for line in (5, 6, 7, 8, 9)])
