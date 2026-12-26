import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from peaches import check


class DiscoveryTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("git"), "Git is required for ignore rules")
    def test_gitignore_preserves_negations_and_explicit_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary).resolve()
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            nested = project / "nested"
            nested.mkdir()
            (project / ".gitignore").write_text("ignored.py\n*.pyi\n")
            (nested / ".gitignore").write_text("!selected.pyi\n")
            ignored = project / "ignored.py"
            retained = nested / "selected.pyi"
            for path in (retained, ignored, nested / "still-ignored.pyi"):
                path.write_text("pass\n")
            subprocess.run(["git", "add", "-f", "ignored.py"], cwd=project, check=True)
            config = project / "pyproject.toml"
            config.write_text("[tool.peaches]\nrespect-gitignore = true\n")
            self.assertEqual([file.path for file in check(config=config).files], [retained.as_posix()])
            self.assertEqual(len(check(ignored, config=config).files), 1)
            with config.open("a") as stream:
                stream.write("force-exclude = true\n")
            self.assertEqual(len(check(ignored, config=config).files), 1)

    def test_force_exclude_checks_explicit_paths_against_configured_roots(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary).resolve()
            source = project / "src"
            excluded = source / "nested" / "generated"
            excluded.mkdir(parents=True)
            config = project / "pyproject.toml"
            config.write_text(
                '[tool.peaches]\nsource-roots = ["src"]\n'
                'exclude = ["nested/generated"]\nforce-exclude = true\n'
            )
            retained, ignored = excluded.parent / "good.py", excluded / "bad.py"
            for path in (retained, ignored):
                path.write_text("pass\n")
            self.assertEqual(
                [file.path for file in check([ignored, excluded, excluded.parent], config=config).files],
                [retained.as_posix()],
            )
            self.assertEqual(len(check(ignored, config=config, exclude=[]).files), 1)

    def test_config_precedence_roots_exclusions_and_stubs(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary).resolve()
            src = project / "src"
            src.mkdir()
            generated = src / "generated"
            generated.mkdir()
            hidden = src / ".env"
            hidden.mkdir()
            generated_file = generated / "bad.py"
            for file in (generated_file, hidden / "bad.py", src / "z.py"):
                file.write_text("pass\n")
            (src / "a.pyi").write_text("pass\n")
            (src / "readme.txt").write_text("ignore\n")
            config = project / "pyproject.toml"
            config.write_text(
                '[tool.peaches]\nsource-roots = ["src", "src/."]\n'
                'exclude = ["generated"]\ntarget-version = "3.12"\n'
            )
            result = check(config=config)
            self.assertEqual(
                [Path(file.path).name for file in result.files], ["a.pyi", "z.py"]
            )
            result = check([src, generated_file], config=config)
            self.assertEqual(len(result.files), 3)
            result = check(config=config, exclude=[], source_roots=[generated])
            self.assertEqual(
                [file.path for file in result.files], [generated_file.as_posix()]
            )
            with self.assertRaises(ValueError):
                check(src / "readme.txt", config=config)
            with self.assertRaises(FileNotFoundError):
                check(src / "missing.py", config=config)
            with self.assertRaises(ValueError):
                check(config=config, feature_version=sys.version_info.minor + 1)

    def test_walk_skips_symlinks_and_explicit_link_deduplicates(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.py"
            source.write_text("pass\n")
            link = root / "link.py"
            directory_link = root / "recursive"
            try:
                link.symlink_to(source)
                directory_link.symlink_to(root, target_is_directory=True)
            except (OSError, NotImplementedError) as error:
                self.skipTest(f"Symlinks unavailable: {error}")
            self.assertEqual(
                [file.path for file in check(root).files], [source.as_posix()]
            )
            self.assertEqual(
                [file.path for file in check([link, root]).files], [link.as_posix()]
            )

    def test_target_grammar_and_host_compile(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "target.py"
            path.write_text("type Alias = int\n")
            self.assertTrue(check(path, feature_version=12).passed)
            target = check(path, feature_version=11).files[0].diagnostics[0]
            self.assertEqual(target.code, "PY003")
            self.assertIn("Python 3.11 grammar", target.message)
            outcome = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "peaches",
                    "check",
                    str(path),
                    "--target-version",
                    "3.11",
                ],
                capture_output=True,
                check=False,
                text=True,
                timeout=10,
            )
            self.assertEqual(outcome.returncode, 1)
            self.assertIn("PY003", outcome.stdout)
            path.write_text("return 1\n")
            host = check(path, feature_version=12).files[0].diagnostics[0]
            self.assertEqual(host.code, "PY001")
            self.assertIn("Host compiler", host.message)
