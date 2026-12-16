import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import BytesIO, TextIOWrapper
from pathlib import Path
from unittest.mock import patch

from peaches import advise, lint, verify
from peaches.cli import main


class PythonVersionAdviceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = self.root / "pyproject.toml"

    def configure(self, floor, dependencies=()):
        self.config.write_text(
            f"[project]\nrequires-python = {json.dumps(floor)}\n"
            f"dependencies = {json.dumps(dependencies)}\n"
            "[tool.peaches.verify]\nadvice = true\n",
            encoding="utf-8",
        )

    def source(self, text, module="example.py"):
        path = self.root / module
        path.write_text(text, encoding="utf-8")
        return path

    def test_grammar_advice_preserves_explicit_target_and_other_stages(self):
        self.configure(">=3.11,<4")
        path = self.source("type Café = int\n")

        report = advise(path, config=self.config)
        self.assertTrue(report.passed)
        assessment, = report.files[0].assessments
        self.assertEqual(assessment.code, "PCH202")
        self.assertEqual(assessment.observation.span.start.line, 1)
        self.assertLessEqual(assessment.observation.span.end.byte_column, len(path.read_bytes()))
        self.assertFalse(advise(path, config=self.config, feature_version=11).passed)
        self.assertFalse(advise(path, config=self.config, advisories=[]).files[0].assessments)
        self.assertTrue(lint(path, config=self.config).passed)

        verified = verify(config=self.config)
        syntax, advice = verified.stages
        self.assertEqual((syntax.outcome, advice.outcome), ("passed", "advisory"))
        self.assertEqual(advice.evidence["files"][0]["assessments"][0]["code"], "PCH202")

    def test_reports_direct_imports_and_skips_guarded_and_relative_imports(self):
        self.configure(">=3.11")
        path = self.source(
            "from typing import override as override_method, Self\n"
            "from itertools import batched\n"
            "from functools import Placeholder\n"
            "try:\n"
            "    from typing import TypeIs\n"
            "except ImportError:\n"
            "    from typing_extensions import TypeIs\n"
            "from .typing import override\n"
        )
        assessments = advise(path, config=self.config).files[0].assessments
        self.assertEqual([item.code for item in assessments], ["PCH203"] * 3)
        self.assertEqual([item.observation.span.start.line for item in assessments], [1, 2, 3])
        self.assertIn("stdlib", assessments[0].consequences[0].assumptions)
        self.assertIn("Python 3.12", assessments[0].observation.statement)

        self.source("", module="typing.py")
        assessments = advise(path, config=self.config).files[0].assessments
        self.assertEqual([item.observation.span.start.line for item in assessments], [2, 3])

    def test_modernization_is_conditional_and_respects_the_declared_floor(self):
        path = self.source(
            "import tomli as toml\n"
            "from typing import Optional, Dict\n"
            "from typing_extensions import Self\n"
        )
        self.configure(">=3.9")
        older = advise(path, config=self.config).files[0].assessments
        self.assertEqual(len(older), 1)
        self.assertIn("dict", older[0].observation.statement)

        self.configure("~=3.11.1")
        newer = advise(path, config=self.config).files[0].assessments
        self.assertEqual([item.code for item in newer], ["PCH204"] * 4)
        for item in newer:
            self.assertEqual(item.alternatives[0].preconditions, ("semantics",))
            self.assertFalse(item.alternatives[0].edits)

        self.configure("<4")
        self.assertFalse(advise(path, config=self.config).files[0].assessments)

    def test_qualified_stdlib_use_requires_an_unshadowed_import(self):
        self.configure(">=3.10")
        path = self.source(
            "import asyncio as aio\n"
            "import typing\n"
            "typing = object()\n"
            "async def one():\n"
            "    async with aio.TaskGroup():\n"
            "        pass\n"
            "def other(aio):\n"
            "    return aio.TaskGroup()\n"
            "if hasattr(aio, 'TaskGroup'):\n"
            "    fallback = aio.TaskGroup\n"
            "example = typing.Self\n"
        )
        finding, = advise(path, config=self.config).files[0].assessments
        self.assertEqual(finding.code, "PCH203")
        self.assertEqual(finding.observation.span.start.line, 5)
        self.assertIn("asyncio.TaskGroup", finding.observation.statement)

    def test_dependency_uses_only_an_applicable_installed_candidate(self):
        self.configure(">=3.11", [
            "sample>=1", "sample<1", "sample; python_version >= '3.12'",
            "sample @ https://example.com/sample.whl",
        ])
        path = self.source("value = 1\n")
        with patch("peaches.python_versions.distribution") as distribution:
            distribution.return_value.version = "1.2"
            distribution.return_value.metadata = {"Requires-Python": ">=3.12"}
            with BytesIO() as output, TextIOWrapper(output, encoding="utf-8") as stdout:
                with redirect_stdout(stdout):
                    result = main(["advise", str(path), "--config", str(self.config), "--json"])
                report = json.loads(output.getvalue())
        self.assertEqual(result, 0)
        self.assertTrue(report["passed"])
        source, project = report["files"]
        self.assertFalse(source["assessments"])
        self.assertEqual(project["path"], self.config.as_posix())
        assessment, = project["assessments"]
        self.assertEqual(assessment["code"], "PCH205")
        self.assertIn("sample 1.2", assessment["observation"]["statement"])
        self.assertEqual(distribution.call_count, 2)

    def test_missing_dependencies_and_outside_sources_are_skipped(self):
        self.configure(">=3.10", ["missing-peaches-test-package"])
        path = self.source("import tomllib\n")
        source, = advise(path, config=self.config).files
        self.assertEqual(source.assessments[0].code, "PCH203")
        with tempfile.TemporaryDirectory() as outside:
            outside_path = Path(outside, "other.py")
            outside_path.write_text("import tomllib\n", encoding="utf-8")
            old_code, = advise(outside_path, config=self.config).files
        self.assertFalse(old_code.assessments)
