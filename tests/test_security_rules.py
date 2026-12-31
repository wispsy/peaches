import tempfile
import unittest
from pathlib import Path

from peaches import lint
from peaches.security_rules import SECURITY_RULES


class SecurityRuleTests(unittest.TestCase):
    def test_exec_calls_resolve_static_names_and_respect_shadowing(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "worker.py"
            path.write_text(
                "import builtins as basic\n"
                "from builtins import exec as run_code\n"
                "exec('pass')\n"
                "basic.exec('pass')\n"
                "run_code('pass')\n"
                "reference = exec\n"
                "worker.exec('pass')\n"
                "def shadow(exec, basic, run_code):\n"
                "    exec('pass')\n"
                "    basic.exec('pass')\n"
                "    run_code('pass')\n",
                encoding="utf-8",
            )
            file, = lint(path, isolated=True, rules=SECURITY_RULES).files
            self.assertEqual(
                [(item.code, item.span.start.line, item.edits) for item in file.diagnostics],
                [("S102", line, ()) for line in (3, 4, 5)],
            )

    def test_broad_handlers_resolve_aliases_and_respect_file_policy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "pyproject.toml"
            config.write_text(
                '[tool.peaches.lint]\nselect = ["S"]\n'
                '[tool.peaches.lint.per-file-ignores]\n"test_*.py" = ["S112"]\n', encoding="utf-8",
            )
            source = (
                "from builtins import BaseException as Broad\n"
                "for item in items:\n"
                "    try: process(item)\n"
                "    except (OSError, Broad): continue\n"
                "try: process(item)\n"
                "except Exception: pass  # noqa: S110\n"
                "try: process(item)\n"
                "except: pass\n"
                "try: process(item)\n"
                "except* Broad: pass\n"
                "try: process(item)\n"
                "except FileNotFoundError: pass\n"
                "def scoped(Exception):\n"
                "    try: process(item)\n"
                "    except Exception: pass\n"
                "try: process(item)\n"
                "except Broad:\n"
                "    log(message)\n"
                "    pass\n"
            )
            for name in ("worker.py", "test_worker.py"):
                (root / name).write_text(source, encoding="utf-8")
            report = lint(config=config)
            self.assertEqual(
                {Path(file.path).name: [(item.code, item.span.start.line, item.edits) for item in file.diagnostics]
                 for file in report.files},
                {"test_worker.py": [("S110", 8, ()), ("S110", 10, ())],
                 "worker.py": [("S112", 4, ()), ("S110", 8, ()), ("S110", 10, ())]},
            )
