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
