import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from parse_py3 import Span

from peaches import BUILTIN_RULES, Finding, Rule, RuleError, lint, preview_fixes, rule_inventory


class RuleTests(unittest.TestCase):
    def test_versioned_profile_inventory_and_failed_gate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            conf = root / "pyproject.toml"
            conf.write_text(
                '[tool.peaches.lint]\nprofile = "wispsy-core-v1"\n'
                '[tool.peaches.lint.per-file-ignores]\n"target.py" = ["F841"]\n'
            )
            source = root / "target.py"
            source.write_text(
                "import os  # noqa: F401\n"
                "def run():\n    unused = 1\n    return undefined\n"
            )
            command = [sys.executable, "-m", "peaches", "lint", "--json", "--config", str(conf)]
            result = subprocess.run(command, check=False, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 1, result.stderr)
            (file,) = json.loads(result.stdout)["files"]
            self.assertEqual([item["code"] for item in file["diagnostics"]], ["F821"])
            self.assertEqual([item["code"] for item in file["suppressed"]], ["F401"])
            inventory = rule_inventory(config=conf, path=str(source), requested=("E701", "E731"))
            rules = {rule["code"]: rule for rule in inventory["rules"]}
            self.assertEqual(rules["F841"]["status"], "qualified")
            self.assertFalse(rules["F841"]["enabled"])
            self.assertEqual(rules["PCH101"]["status"], "experimental")
            self.assertEqual(rules["PCH201"]["status"], "advisory")
            self.assertEqual(rules["E702"]["status"], "experimental")
            self.assertEqual(rules["E731"]["status"], "experimental")
            self.assertEqual(rules["E701"]["status"], "experimental")
            source.write_text("def bad():\n    value = 1\n    global value\n")
            self.assertEqual(lint(config=conf).files[0].diagnostics[0].code, "PY001")
            conf.write_text('[tool.peaches.lint]\nprofile = "wispsy-core-v1"\nignore = ["E731"]\n')
            with self.assertRaisesRegex(ValueError, "outside wispsy-core-v1"):
                lint(config=conf)
            conf.write_text('[tool.peaches.lint]\nprofile = "wispsy-core-v1"\n')
            source.unlink()
            with self.assertRaisesRegex(ValueError, "selected no Python files"):
                lint(config=conf)

    def test_configured_selection_and_severity_are_shared_by_lint_and_fix(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "target.py"
            source.write_text("def function():  \n    global value\n")
            config = root / "pyproject.toml"
            config.write_text(
                "[tool.peaches.lint]\n"
                'select = ["PCH101"]\n'
                "[tool.peaches.lint.severity]\n"
                'PCH101 = "warning"\n'
            )

            report = lint(config=config)
            self.assertTrue(report.passed)
            self.assertEqual(
                [(item.code, item.severity) for item in report.files[0].diagnostics],
                [("PCH101", "warning")],
            )
            self.assertEqual(preview_fixes(config=config), ())
            self.assertEqual(len(preview_fixes(config=config, rules=BUILTIN_RULES)), 1)
            command = [
                sys.executable,
                "-m",
                "peaches",
                "lint",
                "--json",
                "--config",
                str(config),
            ]
            result = subprocess.run(
                command, check=False, capture_output=True, timeout=10
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                json.loads(result.stdout)["files"],
                json.loads(json.dumps(report.to_dict()["files"])),
            )
            explicit = subprocess.run(
                [*command, "--rule", "PCH001"],
                check=False,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(explicit.returncode, 1, explicit.stderr)
            self.assertEqual(
                [
                    item["code"]
                    for item in json.loads(explicit.stdout)["files"][0]["diagnostics"]
                ],
                ["PCH001"],
            )

    def test_lint_inheritance_keeps_globs_relative_to_their_declaring_config(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            member = root / "member"
            member.mkdir()
            (root / "policy.toml").write_text(
                '[tool.peaches]\nsource-roots = ["missing-parent-root"]\n'
                '[tool.peaches.lint]\nprofile = "wispsy-core-v1"\nignore = ["F821"]\n'
                '[tool.peaches.lint.per-file-ignores]\n"member/quiet.py" = ["F401"]\n',
                encoding="utf-8",
            )
            config = member / "pyproject.toml"
            config.write_text(
                '[tool.peaches.lint]\nextend = "../policy.toml"\nignore = []\n'
                'severity = {F821 = "warning"}\n',
                encoding="utf-8",
            )
            for name in ("quiet.py", "loud.py"):
                (member / name).write_text("import json\nprint(missing)\n", encoding="utf-8")

            report = lint(config=config)
            self.assertEqual(
                {Path(file.path).name: [(item.code, item.severity) for item in file.diagnostics]
                 for file in report.files},
                {"loud.py": [("F401", "error"), ("F821", "warning")], "quiet.py": [("F821", "warning")]},
            )
            inventory = rule_inventory(config=config, path=str(member / "quiet.py"))
            self.assertEqual(inventory["profile"], "wispsy-core-v1")
            self.assertFalse(next(rule["enabled"] for rule in inventory["rules"] if rule["code"] == "F401"))

            config.write_text(
                '[tool.peaches.lint]\nextend = "../policy.toml"\nselect = ["F401"]\n'
                'ignore = []\nper-file-ignores = {}\n',
                encoding="utf-8",
            )
            self.assertEqual(
                [[item.code for item in file.diagnostics] for file in lint(config=config).files],
                [["F401"], ["F401"]],
            )

    def test_lint_inheritance_rejects_cycles_and_bad_ancestors(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "pyproject.toml"
            parent = root / "parent.toml"
            config.write_text('[tool.peaches.lint]\nextend = "parent.toml"\n', encoding="utf-8")
            for contents, message in (
                ('extend = "./pyproject.toml"', "inheritance cycle"),
                ('extend = []', "Expected lint.extend"),
                ('ignored = []', "Unknown lint setting"),
                ('profile = "wispsy-core-v1"\nselect = []', "cannot be combined"),
            ):
                with self.subTest(contents=contents):
                    parent.write_text(f"[tool.peaches.lint]\n{contents}\n", encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, message):
                        lint(config=config)
            parent.write_text("[bad", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "parent.toml"):
                lint(config=config)

    def test_nearest_config_and_specific_file_policy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            sub = root / "nested"
            sub.mkdir()
            config = root / "pyproject.toml"
            config.write_text(
                '[tool.peaches.lint]\nselect = ["F"]\nseverity = {F = "info", F821 = "warning"}\n'
                '[tool.peaches.lint.per-file-select]\n"nested/*" = ["F401"]\n'
                '"nested/new.py" = ["F821"]\n'
                '[tool.peaches.lint.per-file-target-version]\n"nested/*" = "3.9"\n'
                '"nested/new.py" = "3.12"\n', encoding="utf-8",
            )
            ordinary = root / "ordinary.py"
            old, new = sub / "old.py", sub / "new.py"
            ordinary.write_text("import os\nprint(missing)\n", encoding="utf-8")
            for path in (old, new):
                path.write_text("import os\nmatch missing:\n    case _:\n        pass\n", encoding="utf-8")

            def diagnostics(report):
                return [(d.code, d.severity) for d in report.files[0].diagnostics]

            self.assertEqual(diagnostics(lint(ordinary, config=config)), [("F401", "info"), ("F821", "warning")])
            self.assertEqual(diagnostics(lint(old, config=config)), [("PY003", "error")])
            self.assertEqual(diagnostics(lint(old, config=config, feature_version=12)), [("F401", "info")])
            self.assertEqual(diagnostics(lint(new, config=config)), [("F821", "warning")])

            command = [sys.executable, "-m", "peaches", "lint", "--json", "new.py"]
            nearest = subprocess.run(command, cwd=sub, capture_output=True, timeout=10)
            self.assertEqual(nearest.returncode, 0, nearest.stderr)
            self.assertEqual(json.loads(nearest.stdout)["files"][0]["diagnostics"][0]["code"], "F821")
            isolated = subprocess.run([*command, "--isolated"], cwd=sub, capture_output=True, timeout=10)
            self.assertEqual(isolated.returncode, 0, isolated.stderr)
            self.assertFalse(json.loads(isolated.stdout)["files"][0]["diagnostics"])
            explicit = subprocess.run([*command, "--rule", "F401"], cwd=sub, capture_output=True, timeout=10)
            self.assertEqual(explicit.returncode, 0, explicit.stderr)
            self.assertEqual(json.loads(explicit.stdout)["files"][0]["diagnostics"][0]["code"], "F401")

    def test_unused_suppressions_account_for_only_enabled_rules(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "pyproject.toml"
            config.write_text(
                '[tool.peaches.lint]\nselect = ["F401", "F821"]\nunused-suppressions = "warning"\n', encoding="utf-8",
            )
            source = root / "audit.py"
            source.write_text(
                '# ruff: noqa: F401\n'
                'import os  # noqa: F401, F821, F841\n'
                'value = 1  # noqa\n'
                'value = 2  # noqa: F841\n'
                'value = 3  # noqa: UNSUPPORTED\n'
                'value = 4  # peaches: ignore[F821]\n', encoding="utf-8",
            )
            report = lint(source, config=config)
            self.assertTrue(report.passed)
            file, = report.files
            self.assertEqual([item.code for item in file.suppressed], ["F401"])
            self.assertEqual(
                [(item.code, item.span.start.line, item.message) for item in file.diagnostics],
                [("PCH002", 1, "Unused suppression for F401"), ("PCH002", 2, "Unused suppression for F821"),
                 ("PCH002", 3, "Unused blanket suppression"), ("PCH002", 6, "Unused suppression for F821")],
            )
            source.write_text("return 1  # noqa: F821\n", encoding="utf-8")
            self.assertEqual([item.code for item in lint(source, config=config).files[0].diagnostics], ["PY001"])

    def test_invalid_configuration_is_rejected_without_loading_rules(self):
        with tempfile.TemporaryDirectory() as temporary:
            config = Path(temporary) / "pyproject.toml"
            for settings, expected in (
                ('select = ["package:rule"]', "Unknown built-in"),
                ('select = ["PCH001", "PCH001"]', "Duplicate"),
                ('severity = { PCH101 = ["warning"] }', "lint.severity"),
                ("selected = []", "Unknown lint setting"),
                ('ignore = ["*"]', "lint.ignore"),
                ('per-file-ignores = { "*.py" = "PCH001" }', "lint.per-file-ignores"),
            ):
                with self.subTest(settings=settings):
                    config.write_text(f"[tool.peaches.lint]\n{settings}\n")
                    with self.assertRaisesRegex(ValueError, expected):
                        lint(config=config)

    def test_suppressions_apply_to_explicit_rules_and_fixes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = root / "project"
            generated = project / "generated" / "nested"
            generated.mkdir(parents=True)
            config = project / "pyproject.toml"
            config.write_text(
                '[tool.peaches.lint]\nignore = ["PCH101", "PY001"]\n'
                "[tool.peaches.lint.per-file-ignores]\n"
                '"generated/*" = ["PCH001"]\n'
            )
            contents = (
                "def function():  \n"
                "    global value\n"
                "value = 1  # peaches: ignore[PCH001, PCH101]  \n"
            )
            retained = project / "target.py"
            excluded = generated / "target.py"
            outside = root / "generated" / "target.py"
            outside.parent.mkdir()
            for source in (retained, excluded, outside):
                source.write_text(contents)
            report = lint([project, outside], config=config, rules=BUILTIN_RULES)
            by_path = {Path(file.path): file.diagnostics for file in report.files}
            self.assertEqual(by_path[excluded], ())
            for source in (retained, outside):
                self.assertEqual(
                    [(item.code, item.span.start.line) for item in by_path[source]],
                    [("PCH001", 1)],
                )
            plans = preview_fixes(project, config=config)
            self.assertEqual([plan.path for plan in plans], [retained])
            plans[0].apply()
            self.assertEqual(
                retained.read_text(),
                contents.replace("function():  \n", "function():\n"),
            )
            self.assertTrue(lint(project, config=config).passed)
            self.assertEqual(preview_fixes(project, config=config), ())

            broken = generated / "broken.py"
            broken.write_text("return 1  # peaches: ignore[PY001]\n")
            report = lint(broken, config=config)
            self.assertEqual(
                [item.code for item in report.files[0].diagnostics], ["PY001"]
            )

    def test_inline_suppression_requires_a_real_comment_on_the_finding_line(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "target.py"
            source.write_text(
                'example = """\n'
                "# peaches: ignore[TEAM001]\n"
                '"""\n'
                "value = 1  # peaches: ignore[TEAM002]\n"
                "value = 2  # peaches: ignore[TEAM001]\n"
            )

            def every_line(context):
                for number in range(1, 6):
                    point = context.position(number, 0)
                    yield Finding(Span(point, point), "Line")

            report = lint(source, rules=[Rule("TEAM001", every_line)])
            self.assertEqual(
                [item.span.start.line for item in report.files[0].diagnostics],
                [1, 2, 3, 4],
            )

    def test_file_suppression_preserves_other_findings_and_the_directive_during_fix(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "pyproject.toml"
            config.write_text('[tool.peaches.lint]\nprofile = "wispsy-core-v1"\n')
            source = root / "target.py"
            source.write_text("import os\n# ruff: noqa: F401\nresult = 2  \n")
            report = lint(source, config=config)
            (file,) = report.files
            self.assertEqual([item.code for item in file.diagnostics], ["PCH001"])
            self.assertEqual([item.code for item in file.suppressed], ["F401"])
            (plan,) = preview_fixes(source, config=config)
            plan.apply()
            self.assertEqual(source.read_text(), "import os\n# ruff: noqa: F401\nresult = 2\n")
            self.assertTrue(lint(source, config=config).passed)

    def test_order_and_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "target.py"
            source.write_text("raise RuntimeError('target must stay inert')\n")

            def evaluate(context):
                yield Finding(context.span(context.tree.body[0]), "test")

            error = Rule("TEAM001", evaluate, requires={"tree"})
            warning = Rule("TEAM002", evaluate, severity="warning", requires={"tree"})
            report = lint(source, rules=[warning, error])
            self.assertFalse(report.passed)
            self.assertEqual(
                [item.code for item in report.files[0].diagnostics],
                ["TEAM001", "TEAM002"],
            )
            self.assertTrue(lint(source, rules=[warning]).passed)
            with self.assertRaisesRegex(RuleError, r"TEAM003 failed .* must declare"):
                lint(source, rules=[Rule("TEAM003", evaluate)])
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                lint(source, rules=[error, error])

    def test_cli_imports_only_an_explicit_external_rule_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "target.py"
            source.write_text("raise RuntimeError('target must stay inert')\n")
            external = root / "team_rules"
            external.mkdir()
            (external / "__init__.py").write_text(
                "from peaches import Finding, Rule\n"
                "def evaluate(context):\n"
                "    yield Finding(context.span(context.tree.body[0]), 'test')\n"
                "example = Rule('TEAM001', evaluate, requires={'tree'})\n"
            )
            command = [
                sys.executable,
                "-m",
                "peaches",
                "lint",
                str(source),
                "--json",
                "--rule",
            ]
            env = os.environ.copy()
            env["PYTHONPATH"] = os.pathsep.join(
                item for item in (str(root), env.get("PYTHONPATH")) if item
            )
            outcome = subprocess.run(
                [*command, "team_rules:example"],
                env=env,
                capture_output=True,
                check=False,
                timeout=10,
            )
            self.assertEqual(outcome.returncode, 1, outcome.stderr)
            payload = json.loads(outcome.stdout)
            self.assertEqual(payload["schema"], 2)
            self.assertEqual(payload["files"][0]["diagnostics"][0]["code"], "TEAM001")
            failed = subprocess.run(
                [*command, "team_rules:missing"],
                env=env,
                capture_output=True,
                check=False,
                timeout=10,
            )
            self.assertEqual(failed.returncode, 2)
            self.assertIn(b"Could not load rule team_rules:missing", failed.stderr)
