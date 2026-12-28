import runpy
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from peaches.coverage import LineCollector, LineCoverage, collect_script_coverage
from peaches.testing import run_tests

SOURCE = "def choose(flag):\n    if flag:\n        return 'yes'\n    return 'no'\n"


class LineCoverageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.src = self.root / "src"
        self.src.mkdir()
        self.subject = self.src / "subject.py"
        self.subject.write_text(SOURCE, encoding="utf-8")
        self.tests = self.root / "tests"
        self.tests.mkdir()
        (self.tests / "test_sample.py").write_text(
            "import unittest\n"
            "from pathlib import Path\n"
            "import sys\n"
            "sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))\n"
            "from subject import choose\n"
            "class Sample(unittest.TestCase):\n"
            "    def test_first(self): self.assertEqual(choose(True), 'yes')\n"
            "    def test_second(self): self.assertEqual(choose(False), 'no')\n",
            encoding="utf-8",
        )

    def test_explicit_script_coverage_can_merge_with_worker_line_facts(self):
        script = self.src / "script.py"
        script.write_text(
            "import sys\n"
            "from pathlib import Path\n"
            "import runpy\n"
            "assert sys.flags.isolated and sys.argv[1:] == ['--choose', 'no']\n"
            "module = runpy.run_path(str(Path(__file__).with_name('subject.py')))\n"
            "assert module['choose'](False) == 'no'\n"
            "raise SystemExit(0)\n",
            encoding="utf-8",
        )
        child = collect_script_coverage(
            script, self.src, ["--choose", "no"], exclude=iter(["script.py"]),
        )
        self.assertEqual(child.files[0].executed, (1, 2, 4))
        worker = run_tests(
            self.tests, select="*.test_first", coverage_source=self.src,
            coverage_exclude=["script.py"],
        )
        self.assertEqual(worker.coverage.merge(child).percent, 100)

    def test_script_coverage_requires_success_and_a_completed_report(self):
        script = self.root / "script.py"
        script.write_text("raise SystemExit(7)\n", encoding="utf-8")
        with self.assertRaises(subprocess.CalledProcessError) as caught:
            collect_script_coverage(script, self.src)
        self.assertEqual(caught.exception.returncode, 7)
        script.write_text("import os\nos._exit(0)\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "complete line coverage report"):
            collect_script_coverage(script, self.src)
        script.write_text("import time\ntime.sleep(10)\n", encoding="utf-8")
        with self.assertRaises(subprocess.TimeoutExpired):
            collect_script_coverage(script, self.src, timeout=0.1)

    def test_script_coverage_rejects_changes_to_a_driver_outside_the_source_root(self):
        script = self.root / "driver.py"
        script.write_text(
            "from pathlib import Path\n"
            "Path(__file__).write_text('pass\\n', encoding='utf-8')\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "Coverage script changed during measurement"):
            collect_script_coverage(script, self.src)

    def test_coverage_rejects_added_and_removed_sources(self):
        generated = self.src / "generated.py"
        with LineCollector(self.src) as collector:
            generated.write_text("value = 1\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "source inventory changed"):
            collector.report()
        with LineCollector(self.src, exclude=["ignored.py"]) as collector:
            (self.src / "ignored.py").write_text("value = 2\n", encoding="utf-8")
        self.assertEqual(tuple(file.path for file in collector.report().files), (
            "generated.py", "subject.py",
        ))
        generated.unlink()
        with self.assertRaisesRegex(ValueError, "source inventory changed"):
            collector.report()

    def test_worker_measurement_merges_matching_sources_and_enforces_threshold(self):
        first = run_tests(
            self.tests,
            select="*.test_first",
            coverage_source=self.src,
            coverage_minimum=90,
        )
        self.assertEqual(first.exit_code, 1)
        self.assertEqual(first.counts["passed"], 1)
        (file,) = first.coverage.files
        self.assertEqual(file.executable, (1, 2, 3, 4))
        self.assertEqual(file.executed, (1, 2, 3))
        self.assertEqual(file.missing, (4,))
        second = run_tests(self.tests, select="*.test_second", coverage_source=self.src)
        merged = first.coverage.merge(second.coverage)
        self.assertEqual(merged.percent, 100)
        self.assertEqual(LineCoverage.from_dict(merged.to_dict()), merged)
        self.subject.write_text(SOURCE + "extra = 1\n", encoding="utf-8")
        updated = run_tests(self.tests, coverage_source=self.src)
        with self.assertRaisesRegex(ValueError, "source revisions differ"):
            merged.merge(updated.coverage)

    def test_public_collector_preserves_source_identity_and_ignores_excluded_paths(
        self,
    ):
        (self.src / "ignore.py").write_text(
            "raise Exception('unreached')\n", encoding="utf-8"
        )
        trace_before = sys.gettrace()
        with LineCollector(self.src, exclude=("ignore.py",)) as collector:
            scope = runpy.run_path(str(self.subject))
            scope["choose"](False)
        self.assertIs(sys.gettrace(), trace_before)
        (file,) = collector.report().files
        self.assertEqual(file.path, "subject.py")
        self.assertEqual(file.missing, (3,))
        self.subject.write_text(SOURCE + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "source changed"):
            collector.report()

    def test_interrupt_keeps_discovered_unfinished_tests_and_discards_coverage(self):
        test = self.tests / "test_sample.py"
        test.write_text(
            test.read_text(encoding="utf-8").replace(
                "    def test_first(self): self.assertEqual(choose(True), 'yes')",
                "    def test_first(self):\n"
                "        import time\n"
                "        while True: time.sleep(0.05)",
            ),
            encoding="utf-8",
        )

        def interrupt(event):
            if event.kind == "test_started":
                raise KeyboardInterrupt

        report = run_tests(self.tests, coverage_source=self.src, on_event=interrupt)
        self.assertTrue(report.interrupted)
        self.assertEqual(report.exit_code, 130)
        self.assertIsNone(report.coverage)
        self.assertEqual(len(report.test_ids), 2)
        self.assertEqual(report.incomplete_test_ids, report.test_ids)
        self.assertIn("interrupted", report.problem)
        self.assertEqual(report.to_dict()["coverage_status"]["state"], "interrupted")

    def test_line_exclusions_are_reported_and_affect_the_threshold(self):
        self.subject.write_text(
            SOURCE.replace("return 'no'", "return 'no'  # ignore this alternative"),
            encoding="utf-8",
        )
        baseline = run_tests(self.tests, select="*.test_first", coverage_source=self.src)
        excluded = run_tests(
            self.tests,
            select="*.test_first",
            coverage_source=self.src,
            coverage_exclude_lines=("ignore this alternative",),
            coverage_minimum=100,
        )
        self.assertEqual(excluded.exit_code, 0)
        self.assertEqual(excluded.coverage.percent, 100)
        (file,) = excluded.coverage.files
        self.assertEqual(file.excluded, (4,))
        self.assertEqual(file.missing, ())
        self.assertEqual(LineCoverage.from_dict(excluded.coverage.to_dict()), excluded.coverage)
        with self.assertRaisesRegex(ValueError, "inventories"):
            baseline.coverage.merge(excluded.coverage)

    def test_line_exclusions_extend_to_fully_excluded_catch_all_cases(self):
        self.subject.write_text(
            """\
def choose(value, guard):
    match value:
        case 0:
            return "zero"
        case [element]:
            return element  # pragma: no cover
        case _ if guard:
            return "guard"  # omit from coverage
        case (
            1 | _
        ):
            message = "fallback"  # pragma: no cover
            return message  # omit from coverage

def partial(value):
    match value:
        case capture:
            message = capture  # pragma: no cover
            return message
""",
            encoding="utf-8",
        )
        with LineCollector(self.src, exclude_lines=("omit from coverage",)) as collector:
            choose = runpy.run_path(str(self.subject))["choose"]
            self.assertEqual(choose(0, False), "zero")
            self.assertEqual(choose(2, False), "fallback")
        (file,) = collector.report().files
        self.assertEqual(file.excluded, (6, 8, 10, 12, 13, 18))
        self.assertEqual(file.executed, (1, 2, 3, 4, 5, 7, 15))
        self.assertEqual(file.missing, (16, 17, 19))

    def test_multiline_decorator_exclusions_omit_complete_definitions(self):
        self.subject.write_text(
            """\
def identity(decorated):
    return decorated

@(
    identity
)
@identity
def skip(
    value,
):  # pragma: no cover
    # Omit this physical line too.
    return value

@identity  # omit this definition
# The second decorator begins on the following line.
@(
    identity
)
class Hidden:
    def method(self):
        return 2

@identity
def visible():
    return 3
""",
            encoding="utf-8",
        )
        with LineCollector(self.src, exclude_lines=("omit this definition",)) as collector:
            self.assertEqual(runpy.run_path(str(self.subject))["visible"](), 3)
        (file,) = collector.report().files
        self.assertEqual(file.excluded, (*range(5, 13), *range(14, 22)))
        self.assertEqual(file.executable, (1, 2, 23, 24, 25))
        self.assertEqual(file.executed, file.executable)

    def test_multiline_plain_definitions_report_physical_exclusions(self):
        self.subject.write_text(
            """\
def keep():
    return 1

async def hidden(
    value,  # pragma: no cover
):
    # The whole definition is excluded.
    return value

class Hidden(
    object,
):  # omit this signature
    # The whole class is excluded.
    field = 2

def partial(
    value,
):
    return value  # pragma: no cover
""",
            encoding="utf-8",
        )
        with LineCollector(self.src, exclude_lines=("omit this signature",)) as collector:
            self.assertEqual(runpy.run_path(str(self.subject))["keep"](), 1)
        (file,) = collector.report().files
        self.assertEqual(file.excluded, (*range(4, 9), *range(10, 15), 19))
        self.assertEqual(file.executable, (1, 2, 16))
        self.assertEqual(file.executed, file.executable)

    def test_ellipsis_stubs_report_excluded_lines(self):
        self.subject.write_text(
            """\
def identity(function):
    return function

@(
    identity
)
async def stub(value): ...

def keep():
    return ...
""",
            encoding="utf-8",
        )
        with LineCollector(self.src) as collector:
            self.assertIs(runpy.run_path(str(self.subject))["keep"](), Ellipsis)
        (file,) = collector.report().files
        self.assertEqual(file.excluded, (5, 6, 7))
        self.assertEqual(file.executable, (1, 2, 9, 10))
        self.assertEqual(file.executed, file.executable)

    def test_joined_threads_are_measured_and_have_a_distinct_scope(self):
        (self.tests / "test_sample.py").write_text(
            "import sys, threading, unittest\nfrom pathlib import Path\n"
            "sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))\n"
            "from subject import choose\n"
            "class Sample(unittest.TestCase):\n"
            "    def test_thread(self):\n"
            "        thread = threading.Thread(target=choose, args=(True,))\n"
            "        thread.start()\n"
            "        thread.join()\n",
            encoding="utf-8",
        )
        baseline = run_tests(self.tests, coverage_source=self.src).coverage
        threaded = run_tests(self.tests, coverage_source=self.src, coverage_threads=True).coverage
        self.assertEqual(baseline.files[0].executed, (1,))
        self.assertEqual(threaded.files[0].executed, (1, 2, 3))
        self.assertEqual(threaded.scope, "joined-threads")
        self.assertEqual(LineCoverage.from_dict(threaded.to_dict()), threaded)
        with self.assertRaisesRegex(ValueError, "scopes differ"):
            baseline.merge(threaded)

    def test_unjoined_thread_cannot_produce_a_complete_report(self):
        release = threading.Event()
        thread = threading.Thread(target=release.wait, name="unfinished")
        before = threading.gettrace()
        try:
            with LineCollector(self.src, include_threads=True) as collector:
                thread.start()
            self.assertIs(threading.gettrace(), before)
            with self.assertRaisesRegex(ValueError, "threads were still running: unfinished"):
                collector.report()
        finally:
            release.set()
            if thread.ident is not None:
                thread.join()

    def test_unjoined_worker_thread_fails_even_after_the_test_returns(self):
        (self.tests / "test_sample.py").write_text(
            "import threading\nimport unittest\n"
            "class Sample(unittest.TestCase):\n"
            "    def test_leaves_thread(self):\n"
            "        worker = threading.Thread(target=threading.Event().wait,\n"
            "                                  name='unjoined-worker', daemon=True)\n"
            "        worker.start()\n",
            encoding="utf-8",
        )
        report = run_tests(self.tests, coverage_source=self.src, coverage_threads=True)
        self.assertEqual(report.counts["passed"], 1)
        self.assertEqual(report.exit_code, 2)
        self.assertIsNone(report.coverage)
        self.assertIn("threads were still running: unjoined-worker", report.problem)
        self.assertEqual(report.to_dict()["coverage_status"]["state"], "incomplete")

    def test_worker_scope_excludes_child_process_execution_and_rejects_tree_requests(self):
        (self.tests / "test_sample.py").write_text(
            "import subprocess\nimport sys\nimport unittest\n"
            "class Sample(unittest.TestCase):\n"
            "    def test_child(self):\n"
            "        subprocess.run([sys.executable, '-I', '-c',\n"
            "            'import runpy, sys; runpy.run_path(sys.argv[1])[\"choose\"](True)',\n"
            f"            {str(self.subject)!r}], check=True)\n",
            encoding="utf-8",
        )
        report = run_tests(
            self.tests, coverage_source=self.src, coverage_process_scope="worker-only",
        )
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(report.coverage.files[0].executed, ())
        payload = report.to_dict()
        self.assertEqual(payload["coverage"]["process_scope"], "worker-only")
        self.assertEqual(payload["coverage_status"]["state"], "complete")
        with self.assertRaisesRegex(ValueError, "Unsupported coverage process scope"):
            run_tests(self.tests, coverage_source=self.src, coverage_process_scope="tree")
        with self.assertRaisesRegex(ValueError, "Unsupported coverage kind"):
            run_tests(self.tests, coverage_source=self.src, coverage_kind="branch")

    def test_worker_trace_replacement_reports_incomplete_coverage(self):
        (self.tests / "test_sample.py").write_text(
            "import sys\nimport unittest\n"
            "class Sample(unittest.TestCase):\n"
            "    def test_disables_trace(self):\n"
            "        sys.settrace(None)\n",
            encoding="utf-8",
        )
        report = run_tests(self.tests, coverage_source=self.src, coverage_minimum=0)
        self.assertEqual(report.exit_code, 2)
        self.assertIsNone(report.coverage)
        self.assertEqual(report.to_dict()["coverage_status"]["state"], "incomplete")
        self.assertIn("worker trace changed", report.problem)
