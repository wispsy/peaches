"""Compare wheel-installed worker line records with coverage.py."""

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--coverage-python", type=Path, default=Path(sys.executable))
    args = parser.parse_args()
    reference = [str(args.coverage_python.absolute()), "-m", "coverage"]
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        src, tests = root / "src", root / "tests"
        src.mkdir()
        tests.mkdir()
        (src / "subject.py").write_text(
            '"""A module docstring.\nWith a continuation.\n"""\n'
            "def choose(flag):\n"
            "    if (\n        flag\n    ):\n"
            "        return (\n            1\n        )\n"
            "    return 0\n\ndef unused():\n"
            '    """A function docstring."""\n    return -1\n'
            "\nclass Contract:\n"
            "    field: int\n"
            "    other: str = 'assigned'\n"
            "    def placeholder(self):\n        ...\n"
            "    @property\n    def inline(self) -> str: ...\n"
            "    async def typed(self, value: int) -> int: ...\n",
            encoding="utf-8",
        )
        (src / "unimported.py").write_text("unreached = 42\n", encoding="utf-8")
        (src / "excluded.py").write_text("excluded = 3\n", encoding="utf-8")
        (src / "pragmas.py").write_text(
            "def suite(flag):\n"
            "    if (\n        flag  # pragma: no cover\n    ):\n"
            "        return 1\n"
            "    else:\n        return 2\n"
            "def optional(flag):\n"
            "    if flag:  # pragma: no branch\n        return 3\n"
            "    return 4\n"
            "def default(): # omit in qualification\n"
            "    return 5\n"
            "class Subject:\n"
            "    @property\n"
            "    def debug(self):  # pragma: no cover\n"
            "        return 6\n"
            "def thread_only(seen):\n"
            "    seen.append(7)\n",
            encoding="utf-8",
        )
        (tests / "test_suite.py").write_text(
            "import sys\nimport threading\nimport unittest\nfrom pathlib import Path\n"
            "sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))\n"
            "from subject import choose\n"
            "from pragmas import optional, suite, thread_only\n"
            "class Sample(unittest.TestCase):\n"
            "    def test_selected(self):\n"
            "        self.assertEqual(choose(True), 1)\n"
            "        self.assertEqual(suite(False), 2)\n"
            "        self.assertEqual(optional(True), 3)\n"
            "        seen = []\n"
            "        thread = threading.Thread(target=thread_only, args=(seen,))\n"
            "        thread.start()\n"
            "        thread.join()\n"
            "        self.assertEqual(seen, [7])\n",
            encoding="utf-8",
        )
        (root / ".coveragerc").write_text(
            "[run]\nsource = src\nomit = */excluded.py\n"
            "[report]\nomit = */excluded.py\nexclude_also = omit in qualification\n",
            encoding="utf-8",
        )
        subprocess.run(
            [*reference, "run", "-m", "unittest", "discover", "-s", "tests"],
            cwd=root,
            check=True,
            timeout=30,
        )
        subprocess.run(
            [*reference, "json", "-o", "reference.json"],
            cwd=root,
            check=True,
            timeout=30,
        )
        expected = {
            Path(path).relative_to("src").as_posix(): (
                data["executed_lines"],
                data["missing_lines"],
                data["excluded_lines"] if path.endswith("/pragmas.py") else [],
            )
            for path, data in json.loads((root / "reference.json").read_text())[
                "files"
            ].items()
        }
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-m",
                "peaches",
                "test",
                "tests",
                "--coverage-source",
                "src",
                "--coverage-exclude",
                "excluded.py",
                "--coverage-exclude-line",
                "omit in qualification",
                "--coverage-threads",
                "--json",
            ],
            cwd=root,
            check=True,
            capture_output=True,
            timeout=30,
        )
        coverage = json.loads(result.stdout)["coverage"]
        if coverage["scope"] != "joined-threads":
            raise SystemExit("Expected joined-thread coverage")
        actual = {
            file["path"]: (file["executed"], file["missing"], file["excluded"])
            for file in coverage["files"]
        }
        if actual != expected:
            raise SystemExit(
                f"Line records differ\ncoverage.py: {expected}\nPeaches: {actual}"
            )
        version = subprocess.check_output(
            [*reference, "--version"], cwd=root, timeout=30, text=True
        )
        print(
            f"{version.splitlines()[0]} matched {len(actual)} files and {coverage['statements']} lines"
        )


if __name__ == "__main__":
    main()
