import tempfile
import unittest
from pathlib import Path
from textwrap import dedent

from peaches.testing import raises, run_tests


class NativeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def write(self, name, source):
        path = self.directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dedent(source), encoding="utf-8")

    def test_monkeypatch_delenv_restores_an_empty_value_and_missing_state(self):
        self.write("test_env.py", """
            import os
            from peaches.testing import raises

            def test_remove(monkeypatch):
                key = '_PEACHES_DELENV_FIXTURE'
                monkeypatch.setenv(key, '')
                with monkeypatch.context() as scoped:
                    scoped.delenv(key)
                    assert key not in os.environ
                    scoped.delenv(key, raising=False)
                    with raises(KeyError):
                        scoped.delenv(key)
                assert os.environ[key] == ''
        """)
        report = run_tests(self.directory, backend="native")
        self.assertTrue(report.passed, report.to_dict())

    def test_collects_expanded_cases_and_selects_exact_parameter_id(self):
        self.write(
            "test_sample.py",
            """
            from peaches.testing import parametrize, raises

            @parametrize("sign", [1, 2], ids=["one", "two"])
            @parametrize(("value", "expected"), [(1, 1), (2, 2)])
            def test_calculate(value, expected, sign):
                assert sign * value == sign * expected
                with raises(ValueError, match="invalid") as caught:
                    int("bad")
                assert caught.value.args
            """,
        )
        expected = tuple(
            f"test_sample.test_calculate[{label}]"
            for label in (
                "1-1-one",
                "1-1-two",
                "2-2-one",
                "2-2-two",
            )
        )
        discovered = run_tests(self.directory, backend="native", list_only=True)
        self.assertTrue(discovered.passed, discovered.problem)
        self.assertEqual(discovered.test_ids, expected)
        self.assertFalse(sum(discovered.counts.values()))
        report = run_tests(self.directory, backend="native", select=expected[2])
        self.assertTrue(report.passed, report.problem)
        self.assertEqual(report.test_ids, (expected[2],))
        self.assertEqual(report.counts["passed"], 1)

    def test_native_assertions_and_errors_use_shared_report(self):
        self.write(
            "test_sample.py",
            """
            def test_ok(): assert 2 + 2 == 4
            def test_assert(): assert False, 'assertion text'
            def test_error(): raise TypeError('unexpected exception')
            """,
        )
        report = run_tests(self.directory, backend="native")
        self.assertEqual(report.exit_code, 1)
        self.assertEqual(
            {key: report.counts[key] for key in ("passed", "failure", "error")},
            {"passed": 1, "failure": 1, "error": 1},
        )
        self.assertTrue(
            any("assertion text" in (event.detail or "") for event in report.events)
        )

    def test_long_string_parameters_have_stable_short_default_labels(self):
        self.write(
            "test_labels.py",
            """
            from peaches.testing import parametrize

            @parametrize("body", ["x" * 100, "y" * 101])
            def test_size(body):
                assert len(body) in (100, 101)
            """,
        )
        report = run_tests(self.directory, backend="native")
        self.assertTrue(report.passed, report.problem)
        self.assertEqual(
            report.test_ids,
            (f"test_labels.test_size[{'x' * 100}]", "test_labels.test_size[body1]"),
        )

    def test_raises_checks_missing_mismatched_and_unexpected_exceptions(self):
        with (
            self.assertRaisesRegex(AssertionError, "Expected ValueError"),
            raises(ValueError),
        ):
            pass
        with (
            self.assertRaisesRegex(AssertionError, "did not match"),
            raises(ValueError, match="other"),
        ):
            raise ValueError("actual")
        with self.assertRaises(TypeError), raises(ValueError):
            raise TypeError("unexpected")

    def test_fixtures_share_values_within_cases_and_clean_up_in_reverse_order(self):
        self.write(
            "conftest.py",
            """
            from peaches.testing import fixture

            @fixture
            def seed():
                print('start seed')
                yield []
                print('stop seed')

            @fixture
            def label(): return 'ancestor'
            """,
        )
        self.write(
            "nested/conftest.py",
            """
            from peaches.testing import fixture

            @fixture
            def label(): return 'nearby'

            @fixture
            def composed(seed):
                print('start composed')
                yield seed
                print('stop composed')
            """,
        )
        self.write(
            "nested/test_sample.py",
            """
            from peaches.testing import fixture, parametrize

            @fixture(name='label')
            def local_label(): return 'module'

            @parametrize('case', [1, 2])
            def test_composition(case, seed, composed, label):
                assert seed is composed and not seed
                assert label == 'module'
                seed.append(case)
                print(f'body {case}')
                assert case == 2
            """,
        )
        report = run_tests(self.directory, backend="native")
        self.assertEqual(report.counts["failure"], 1)
        self.assertEqual(report.counts["passed"], 1)
        self.assertEqual(
            report.stdout.splitlines(),
            [
                "start seed",
                "start composed",
                "body 1",
                "stop composed",
                "stop seed",
                "start seed",
                "start composed",
                "body 2",
                "stop composed",
                "stop seed",
            ],
        )

    def test_fixture_graph_errors_are_reported_before_selected_tests_run(self):
        self.write(
            "test_sample.py",
            """
            from peaches.testing import fixture

            @fixture
            def left(right): return right

            @fixture
            def right(left): return left

            def test_valid(): print('ran')
            def test_cycle(left): pass
            def test_missing(absent): pass
            """,
        )
        cycle = run_tests(
            self.directory, backend="native", select=["*.test_valid", "*.test_cycle"]
        )
        self.assertEqual(cycle.exit_code, 2)
        self.assertIn("left -> right -> left", cycle.problem)
        self.assertEqual(cycle.stdout, "")
        missing = run_tests(self.directory, backend="native", select="*.test_missing")
        self.assertEqual(missing.exit_code, 2)
        self.assertIn("Unknown fixture 'absent'", missing.problem)
        valid = run_tests(self.directory, backend="native", select="*.test_valid")
        self.assertTrue(valid.passed, valid.problem)
        self.assertEqual(valid.stdout.splitlines(), ["ran"])

    def test_fixture_cleanup_when_later_setup_fails(self):
        self.write(
            "test_sample.py",
            """
            from peaches.testing import fixture

            @fixture
            def held():
                print('acquired')
                yield None
                print('released')

            @fixture
            def broken(held): raise RuntimeError('setup failed')

            def test_unrun(broken): print('body')
            """,
        )
        report = run_tests(self.directory, backend="native")
        self.assertEqual(report.counts["error"], 1)
        self.assertTrue(
            any("setup failed" in (event.detail or "") for event in report.events)
        )
        self.assertEqual(report.stdout.splitlines(), ["acquired", "released"])

    def test_builtin_temp_and_patching_are_restored_after_test_failure(self):
        self.write(
            "test_sample.py",
            """
            import os
            import sys
            from pathlib import Path

            temp = None
            key = 'PEACHES_TEST_PATCH'
            original = os.environ.get(key)
            original_cwd = Path.cwd()

            def test_01_mutate(tmp_path, monkeypatch):
                global temp
                temp = tmp_path
                assert isinstance(tmp_path, Path)
                assert tmp_path == tmp_path.resolve()
                (tmp_path / 'file').touch()
                monkeypatch.setenv(key, 'temporary')
                monkeypatch.setattr(sys, '_peaches_test_patch', 'value', raising=False)
                monkeypatch.setattr('os.getpid', lambda: 1)
                monkeypatch.chdir(tmp_path)
                assert os.environ[key] == 'temporary' and os.getpid() == 1
                assert Path.cwd() == tmp_path
                assert False, 'deliberate failure'

            def test_02_restored():
                assert temp is not None and not temp.exists()
                assert os.environ.get(key) == original
                assert not hasattr(sys, '_peaches_test_patch')
                assert os.getpid() != 1
                assert Path.cwd() == original_cwd
            """,
        )
        report = run_tests(self.directory, backend="native")
        self.assertEqual(report.counts["passed"], 1)
        self.assertEqual(report.counts["failure"], 1)
        self.assertTrue(
            any("deliberate failure" in (event.detail or "") for event in report.events)
        )

    def test_nested_monkeypatch_restores_outer_state_when_a_block_raises(self):
        self.write(
            "test_sample.py",
            """
            import os
            from pathlib import Path
            from peaches.testing import raises

            def test_scoped(tmp_path, monkeypatch):
                key = 'PEACHES_SCOPED_PATCH'
                original_cwd = Path.cwd()
                monkeypatch.setenv(key, 'outer')
                with raises(RuntimeError, match='stop'):
                    with monkeypatch.context() as scoped:
                        scoped.setenv(key, 'inner')
                        scoped.chdir(tmp_path)
                        assert Path.cwd() == tmp_path
                        with scoped.context() as nested:
                            nested.setenv(key, 'nested')
                            assert os.environ[key] == 'nested'
                        assert os.environ[key] == 'inner'
                        raise RuntimeError('stop')
                assert os.environ[key] == 'outer'
                assert Path.cwd() == original_cwd
            """,
        )
        report = run_tests(self.directory, backend="native")
        self.assertTrue(report.passed, report.events)
        self.assertEqual(report.counts["passed"], 1)

    def test_builtin_capture_separates_python_and_descriptor_output(self):
        self.write(
            "test_sample.py",
            r"""
            import os
            import subprocess
            import sys

            def test_sys(capsys):
                print('captured text')
                print('captured error', file=sys.stderr)
                os.write(1, b'bypassed text capture\n')
                assert capsys.readouterr() == ('captured text\n', 'captured error\n')
                assert capsys.readouterr() == ('', '')

            def test_fd(capfd):
                print('text via descriptor')
                os.write(2, b'raw stderr\n')
                subprocess.run([sys.executable, '-c', "print('child stdout')"], check=True)
                captured = capfd.readouterr()
                assert captured.out == 'text via descriptor\nchild stdout\n', captured
                assert captured.err == 'raw stderr\n'
                assert capfd.readouterr() == ('', '')
                print('unread captured text')

            def test_restored():
                print('restored stdout')
            """,
        )
        report = run_tests(self.directory, backend="native")
        self.assertTrue(report.passed, report.events)
        self.assertEqual(
            report.stdout.splitlines(),
            ["bypassed text capture", "unread captured text", "restored stdout"],
        )
