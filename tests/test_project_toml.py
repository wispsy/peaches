import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from peaches.checker import check
from peaches.rules import lint


class ProjectTomlTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.config = self.root / "peaches.toml"
        self.config.write_text('[tool.peaches.lint]\nselect = ["RUF200"]\n', encoding="utf-8")

    def test_recursive_selection_and_multibyte_crlf_coordinates(self):
        malformed = self.root / "workspace" / "pyproject.toml"
        malformed.parent.mkdir()
        malformed.write_bytes('a = 1\r\n"café" = [1 2]\r\n'.encode())
        (self.root / "pyproject.toml").write_text("[tool.example]\n", encoding="utf-8")
        (self.root / "unrelated.toml").write_text("[bad\n", encoding="utf-8")
        source = self.root / "example.py"
        source.write_text("import os\n", encoding="utf-8")

        report = lint(self.root, config=self.config)
        self.assertEqual(
            [Path(item.path) for item in report.files],
            [source, self.root / "pyproject.toml", malformed],
        )
        (diagnostic,) = report.files[-1].diagnostics
        self.assertEqual(diagnostic.code, "RUF200")
        self.assertEqual(diagnostic.span.start.line, 2)
        self.assertEqual(diagnostic.span.start.byte_column, len('"café" = [1 '.encode()))
        self.assertEqual(diagnostic.span.start.byte_offset, len('a = 1\r\n"café" = [1 '.encode()))
        self.assertFalse(report.passed)
        self.assertEqual([Path(item.path) for item in check(self.root, config=self.config).files], [source])

    def test_severity_excludes_and_required_syntax_are_independent(self):
        invalid = self.root / "pyproject.toml"
        invalid.write_text("value =", encoding="utf-8")
        with self.config.open("a", encoding="utf-8") as config:
            config.write('severity = {RUF200 = "warning"}\n')
            config.write('[tool.peaches.lint.per-file-ignores]\n"project/pyproject.toml" = ["RUF200"]\n')
        nested = self.root / "project" / "pyproject.toml"
        nested.parent.mkdir()
        nested.write_text("[bad\n", encoding="utf-8")
        report = lint(self.root, config=self.config)
        self.assertTrue(report.passed)
        files = {Path(file.path): file for file in report.files}
        self.assertEqual(files[invalid].diagnostics[0].span.start.byte_column, 7)
        self.assertEqual(files[invalid].diagnostics[0].severity, "warning")
        self.assertFalse(files[nested].diagnostics)

    def test_invalid_utf8_is_a_finding_and_invalid_active_config_is_an_error(self):
        invalid = self.root / "pyproject.toml"
        invalid.write_bytes(b'# title\r\ntext = "\xff"\n')
        command = [sys.executable, "-I", "-m", "peaches", "lint", "--rule", "RUF200", "--json", invalid.name]
        options = {"cwd": self.root, "capture_output": True, "env": dict(os.environ, PYTHONUTF8="1"), "timeout": 30}
        result = subprocess.run(command, **options)
        self.assertEqual(result.returncode, 2)
        result = subprocess.run([*command, "--config", str(self.config)], **options)
        self.assertEqual(result.returncode, 1, result.stderr)
        (diagnostic,) = json.loads(result.stdout)["files"][0]["diagnostics"]
        self.assertEqual(diagnostic["code"], "RUF200")
        self.assertEqual(diagnostic["span"]["start"], {"line": 2, "byte_column": 8, "byte_offset": 17})

    def test_parser_nesting_limit_is_an_operational_error(self):
        invalid = self.root / "pyproject.toml"
        invalid.write_bytes(b"value = " + b"[" * 100 + b"0" + b"]" * 100)
        result = subprocess.run(
            [sys.executable, "-I", "-m", "peaches", "lint", "--isolated", "--rule", "RUF200",
             "--json", invalid.name],
            cwd=self.root, capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"nesting limit", result.stderr)

    def test_isolation_keeps_the_root_project_as_a_lint_input(self):
        root_project = self.root / "pyproject.toml"
        member_project = self.root / "packages" / "build" / "pyproject.toml"
        member_project.parent.mkdir(parents=True)
        root_project.write_text("[bad", encoding="utf-8")
        member_project.write_text("[tool.example]\n", encoding="utf-8")
        command = [sys.executable, "-I", "-m", "peaches", "lint", "--rule", "RUF200", "--json"]
        paths = [root_project.name, member_project.relative_to(self.root).as_posix()]
        options = {"cwd": self.root, "capture_output": True, "timeout": 30}
        active = subprocess.run([*command, *paths], **options)
        self.assertEqual(active.returncode, 2)
        self.assertFalse(active.stdout)
        self.assertTrue(active.stderr)
        isolated = subprocess.run([*command, "--isolated", *paths], **options)
        self.assertEqual(isolated.returncode, 1, isolated.stderr)
        self.assertFalse(isolated.stderr)
        files = {item["path"]: item["diagnostics"] for item in json.loads(isolated.stdout)["files"]}
        self.assertEqual(files.keys(), set(paths))
        self.assertEqual([item["code"] for item in files[root_project.name]], ["RUF200"])
        self.assertFalse(files[paths[1]])
        conflict = subprocess.run([*command, "--isolated", "--config", str(self.config), *paths], **options)
        self.assertEqual(conflict.returncode, 2)
        self.assertFalse(conflict.stdout)

    def lint_metadata(self, source):
        path = self.root / "pyproject.toml"
        path.write_text(source, encoding="utf-8")
        return lint(path, config=self.config).files[0].diagnostics

    def test_shared_primitives_validate_requirement_syntax_without_runtime_markers(self):
        prefix = '[project]\nname = "example"\nversion = "v1.0RC2"\n'
        self.assertFalse(self.lint_metadata(
            prefix + """dependencies = ["Demo===vendor-build; extras == 'custom'"]\n""",
        ))
        (finding,) = self.lint_metadata(prefix + """dependencies = ["Demo; unknown == 'custom'"]\n""")
        self.assertEqual(finding.code, "RUF200")
        self.assertEqual(finding.span.start.line, 4)
        self.assertIn("invalid requirement", finding.message)

    def test_spdx_expression_validation_preserves_license_key_span(self):
        prefix = '[project]\nname = "demo"\nversion = "1"\n'
        self.assertFalse(self.lint_metadata(prefix + 'license = "mit or LicenseRef-Private"\n'))
        (finding,) = self.lint_metadata(prefix + 'license = "MIT WITH Unknown-exception"\n')
        self.assertEqual(finding.code, "RUF200")
        self.assertEqual(finding.span.start.line, 4)
        self.assertEqual(finding.span.start.byte_column, 0)
        self.assertEqual(finding.span.end.byte_column, len("license"))

    def test_project_identity_and_static_dynamic_contract(self):
        findings = self.lint_metadata(
            '[project]\nname = "-invalid"\nversion = "not a version"\n'
            'requires-python = "3.12"\nunknown = true\n'
            'dynamic = ["version", "name", "dependencies"]\n'
        )
        self.assertEqual({d.code for d in findings}, {"RUF200"})
        self.assertEqual({(d.span.start.line, d.span.start.byte_column) for d in findings}, {(line, 0) for line in range(2, 7)})
        self.assertEqual(
            {d.message.partition("pyproject.toml: ")[2] for d in findings},
            {
                "project.name: expected a valid distribution name",
                "project.version: expected a PEP 440 version string",
                "project.version: cannot be both static and dynamic",
                "project.requires-python: expected a Python version specifier string",
                "project.unknown: unknown metadata field",
                "project.dynamic: 'name' is not a dynamic metadata field",
            },
        )

    def test_metadata_key_spans_for_dotted_paths_inline_tables_and_quoted_keys(self):
        source = (
            'project.name = "sample"\r\n'
            'project.version = "1"\r\n'
            "project.description = '''\r\n"
            'project.scripts.fake = "ignored"\r\n'
            "'''''\r\n"
            'project.scripts = {"café" = "demo:main", "bad.name" = "demo"}\r\n'
            '[project.entry-points."a.b"]\r\n'
            '"bad\\u002Eentry" = false\r\n'
            '[[project.authors]]\r\n'
            'email = "invalid"\r\n'
        )
        path = self.root / "pyproject.toml"
        data = source.encode()
        path.write_bytes(data)
        findings = lint(path, config=self.config).files[0].diagnostics
        spans = {d.message.split(": ")[1]: d.span for d in findings}
        expected = {
            "project.description": (3, b"description"),
            "project.scripts.bad.name": (6, b'"bad.name"'),
            "project.entry-points.a.b.bad.entry": (8, b'"bad\\u002Eentry"'),
            "project.authors": (9, b"authors"),
        }
        self.assertEqual(spans.keys(), expected.keys())
        for field, (line, key) in expected.items():
            with self.subTest(field=field):
                span = spans[field]
                offset = data.index(key)
                self.assertEqual(span.start.line, line)
                self.assertEqual(span.start.byte_column, offset - data.rfind(b"\n", 0, offset) - 1)
                self.assertEqual((span.start.byte_offset, span.end.byte_offset), (offset, offset + len(key)))

    def test_missing_field_uses_containing_table_key(self):
        findings = self.lint_metadata('# comment\n[build-system]\nbuild-backend = "backend"\n')
        diagnostic, = findings
        self.assertEqual(diagnostic.span.start.line, 2)
        self.assertEqual(diagnostic.span.start.byte_column, 1)
        self.assertEqual(diagnostic.span.end.byte_column, 13)

    def test_only_same_line_toml_comments_suppress_metadata(self):
        path = self.root / "pyproject.toml"
        path.write_bytes((
            '[project]\r\n'
            'name = "bad name" # peaches: ignore[RUF200]\r\n'
            'version = "bad # peaches: ignore[RUF200]"\r\n'
            'description = """café\r\n# peaches: ignore[RUF200]\r\n"""\r\n'
            'readme = "missing.md" # noqa: RUF200\r\n'
        ).encode())
        report = lint(path, config=self.config)
        file, = report.files
        self.assertEqual([item.span.start.line for item in file.diagnostics], [3, 4, 7])
        self.assertEqual([item.span.start.line for item in file.suppressed], [2])
        self.assertEqual(report.to_dict(schema=2)["files"][0]["suppressed"][0]["code"], "RUF200")
        self.assertNotIn("suppressed", report.to_dict(schema=1)["files"][0])

        path.write_bytes(b'name = [1 2] # peaches: ignore[RUF200]\r\n')
        file, = lint(path, config=self.config).files
        self.assertEqual([item.code for item in file.diagnostics], ["RUF200"])
        self.assertFalse(file.suppressed)

    def test_project_metadata_accepts_tool_only_and_appendable_dynamic_values(self):
        for source in (
            '[tool.example]\nname = "workspace"\n',
            '[project]\nname = "sample"\ndynamic = ["version", "keywords"]\nkeywords = ["test"]\n',
            '[project]\nname = "Test_Project"\nversion = "1!2.3rc1+local"\nrequires-python = ">=3.12,<4"\n',
        ):
            with self.subTest(source=source):
                self.assertFalse(self.lint_metadata(source))

    def test_project_table_requires_identity_and_well_typed_values(self):
        for source, fields in (
            ('project = 1\n', {"project"}),
            ('[project]\n', {"project.name", "project.version"}),
            ('[project]\nname = "sample"\nversion = 1\ndynamic = "version"\n'
             'description = 2\nkeywords = [1]\nclassifiers = 1\n',
             {"project.version", "project.dynamic", "project.description", "project.keywords", "project.classifiers"}),
        ):
            with self.subTest(source=source):
                messages = [d.message.removeprefix("Invalid pyproject.toml: ") for d in self.lint_metadata(source)]
                self.assertEqual({message.split(":")[0] for message in messages}, fields)

    def test_build_system_dependencies_and_normalized_group_references(self):
        (self.root / "source").mkdir()
        (self.root / "backend").mkdir()
        self.assertFalse(self.lint_metadata(
            '[build-system]\nrequires = ["build>=1", "backend @ https://example.invalid/backend.whl"]\n'
            'build-backend = "backend.impl:build.hooks"\nbackend-path = [".", "source/../backend"]\n'
            '[project]\nname = "sample"\nversion = "1"\n'
            'dependencies = ["sample[feature]", "requests>=2; python_version > \'3.12\'"]\n'
            '[project.optional-dependencies]\nfeature = ["requests"]\n'
            '[dependency-groups]\nDev_Test = ["pytest"]\n'
            'dev = [{include-group = "dev-test"}, {include-group = "DEV_TEST"}]\n'
        ))

    def test_rejects_invalid_build_and_dependency_metadata(self):
        findings = self.lint_metadata(
            '[build-system]\nbuild-backend = "too:many:parts"\nbackend-path = ["../outside"]\n'
            '[project]\nname = "sample"\nversion = "1"\ndependencies = ["requests => 2"]\n'
            '[project.optional-dependencies]\nCase_Name = []\ncase-name = [1]\n'
            '[dependency-groups]\nfirst = [{include-group="second"}, {include-group="missing"}]\n'
            'second = [{include-group="FIRST"}, {include-group="first", extra=true}]\n'
        )
        messages = "\n".join(d.message for d in findings)
        for expected in (
            "build-system.requires: required", "build-system.build-backend: expected",
            "build-system.backend-path: expected", "project.dependencies: invalid requirement",
            "normalize to the same name", "project.optional-dependencies.case-name: expected",
            "unknown included group 'missing'", "expected a requirement or include-group table",
            "cyclic includes",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, messages)

    def test_valid_presentation_and_legacy_license_metadata(self):
        licenses = self.root / "licenses" / "vendor"
        licenses.mkdir(parents=True)
        (licenses / "LICENSE-BSD").write_text("license", encoding="utf-8")
        for name in ("NOTICE", "README.MD", "LICENSE"):
            (self.root / name).write_text("text", encoding="utf-8")
        self.assertFalse(self.lint_metadata(
            '[project]\nname = "sample"\nversion = "1"\n'
            'readme = {text="Read me", content-type="text/plain; charset=UTF-8"}\n'
            'license = "mit OR Apache-2.0"\nlicense-files = ["licenses/**/LICEN[CS]E*", "NOTICE"]\n'
            'authors = [{name="Author", email="author@example.invalid"}]\n'
            'maintainers = [{email="maintainer@example.invalid"}]\n'
            'import-names = ["example.sample", "_internal ; private"]\nimport-namespaces = ["example"]\n'
            '[project.scripts]\nhello = "example.sample:main"\n'
            '[project.entry-points."example.plugins"]\nplugin = "example.sample"\n'
            '[project.urls]\nSource = "https://example.invalid/project"\n'
            '[tool.example]\narbitrary = 1\n'
        ))
        self.assertFalse(self.lint_metadata(
            '[project]\nname = "sample"\nversion = "1"\n'
            'readme = "README.MD"\nlicense = {file="LICENSE"}\nlicense-files = []\n'
        ))

    def test_referenced_files_are_relative_to_each_project(self):
        workspace = self.root / "pkg"
        workspace.mkdir()
        (self.root / "README.md").write_text("unrelated readme", encoding="utf-8")
        (workspace / "COPYING").mkdir()
        (workspace / "LICENSE").write_bytes(b"invalid \xff")
        (workspace / "backend.py").write_text("raise RuntimeError", encoding="utf-8")
        project = workspace / "pyproject.toml"
        project.write_text(
            '[project]\nname = "sample"\nversion = "1"\n'
            'readme = {file = "README.md", content-type = "text/markdown"}\n'
            'license = {file = "COPYING"}\nlicense-files = ["LICENSE", "NOTICE*"]\n'
            '[build-system]\nrequires = []\nbackend-path = ["backend.py"]\n',
            encoding="utf-8",
        )
        file, = (file for file in lint(self.root, config=self.config).files if Path(file.path) == project)
        self.assertEqual(Path(file.path), project)
        self.assertEqual(
            [diagnostic.message.removeprefix("Invalid pyproject.toml: ") for diagnostic in file.diagnostics],
            [
                "project.readme.file: 'README.md': file does not exist",
                "project.license.file: 'COPYING': expected a regular file",
                "project.license-files: 'LICENSE' matched 'LICENSE': expected utf-8 text",
                "project.license-files: 'NOTICE*' does not match any files",
                "build-system.backend-path: 'backend.py': expected a directory",
            ],
        )

    def test_declared_readme_charset_and_recursive_license_pattern(self):
        (self.root / "description").write_bytes("café".encode("latin-1"))
        (self.root / "licenses").mkdir()
        (self.root / "licenses" / "NOTICE").write_text("notice", encoding="utf-8")
        self.assertFalse(self.lint_metadata(
            '[project]\nname = "sample"\nversion = "1"\n'
            'readme = {file = "description", content-type = "text/plain; charset=latin-1"}\n'
            'license-files = ["licenses/**"]\n'
        ))
        findings = self.lint_metadata(
            '[project]\nname = "sample"\nversion = "1"\nlicense-files = ["licenses/notice"]\n'
        )
        self.assertIn("does not match any files", findings[0].message)

    def test_license_globs_matching_only_the_root_report_no_files(self):
        findings = self.lint_metadata(
            '[project]\nname = "sample"\nversion = "1"\nlicense-files = [".", "././"]\n'
        )
        self.assertEqual(len(findings), 2)
        self.assertTrue(all("does not match any files" in item.message for item in findings))

    def test_file_and_backend_symlinks_cannot_escape_the_project(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        external = Path(outside.name)
        (external / "README.md").write_text("outside", encoding="utf-8")
        try:
            (self.root / "README.md").symlink_to(external / "README.md")
            (self.root / "backend").symlink_to(external, target_is_directory=True)
        except OSError:
            self.skipTest("symlink creation is unavailable")
        findings = self.lint_metadata(
            '[project]\nname = "sample"\nversion = "1"\nreadme = "README.md"\n'
            'license-files = ["backend/*"]\n[build-system]\nrequires = []\nbackend-path = ["backend"]\n'
        )
        self.assertEqual(len(findings), 3)
        self.assertTrue(all("resolves outside the project" in item.message for item in findings))

    def test_rejects_malformed_readme_license_entry_points_and_contacts(self):
        findings = self.lint_metadata(
            '[project]\nname = "sample"\nversion = "1"\n'
            'readme = {text="Read me", file="README.md"}\nlicense = "not-spdx"\n'
            'license-files = ["/LICENSE", "../LICENSE", "bad[z-a]", "bad["]\n'
            'authors = [{name="Author, Jr."}, {email="not-an-address"}]\n'
            'maintainers = ["maintainer"]\n'
            'import-names = ["namespace", "bad; unknown"]\nimport-namespaces = ["namespace"]\n'
            'urls = {Source=3}\n'
            '[project.scripts]\nhello = "example"\n'
            '[project.entry-points.console_scripts]\nhello = "example:main"\n'
            '[project.entry-points.hook.nested]\nother = "example:other"\n'
            '[tool]\ninvalid = true\n'
        )
        messages = "\n".join(d.message for d in findings)
        for field in (
            "project.readme", "project.license", "project.license-files", "project.authors",
            "project.maintainers", "project.import-names", "project.urls", "project.scripts.hello",
            "project.entry-points.console_scripts", "project.entry-points.hook.nested", "tool.invalid",
        ):
            with self.subTest(field=field):
                self.assertIn(f"{field}:", messages)
        self.assertEqual(messages.count("invalid relative glob"), 4)
