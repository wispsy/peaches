"""Qualify the wheel and sdist in clean environments."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(command, cwd, *, capture_output=False):
    try:
        return subprocess.run(
            command, cwd=cwd, check=True, timeout=180, capture_output=capture_output
        )
    except subprocess.CalledProcessError as error:
        if error.stdout:
            sys.stdout.buffer.write(error.stdout)
        if error.stderr:
            sys.stderr.buffer.write(error.stderr)
        raise


def main():
    artifacts = Path(sys.argv[1]).resolve()
    for pattern in ("*.whl", "*.tar.gz"):
        (artifact,) = artifacts.glob(pattern)
        with tempfile.TemporaryDirectory(prefix="peaches-installed-") as path:
            outside = Path(path)
            environment = outside / "env"
            run(["uv", "venv", str(environment), "--python", sys.executable], outside)
            python = environment / (
                "Scripts/python.exe" if os.name == "nt" else "bin/python"
            )
            run(
                [
                    "uv",
                    "pip",
                    "install",
                    "--python",
                    str(python),
                    str(artifact),
                ],
                outside,
            )
            run(
                [
                    str(python),
                    "-I",
                    "-c",
                    "import sys; from importlib.util import find_spec; from peaches import cli; "
                    "assert find_spec('packaging') is None, 'Unexpected runtime Packaging dependency'; "
                    "assert 'evok' not in sys.modules, 'Peaches CLI preloaded Evok before test coverage'",
                ],
                outside,
            )
            run(
                [
                    str(python),
                    "-I",
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    str(ROOT / "tests"),
                    "-p",
                    "test_test*.py",
                    "-v",
                ],
                outside,
            )
            entry_point = python.with_name(
                "peaches.exe" if os.name == "nt" else "peaches"
            )
            verification = run(
                [
                    str(entry_point),
                    "verify",
                    "--config",
                    str(ROOT / "pyproject.toml"),
                    "--json",
                ],
                outside,
                capture_output=True,
            )
            unified = json.loads(verification.stdout)
            results = {stage["name"]: stage for stage in unified["stages"]}
            if unified["schema"] != 1 or not unified["passed"] or {
                name: stage["outcome"] for name, stage in results.items()
            } != {"syntax": "passed", "lint": "passed", "tests": "passed"}:
                raise SystemExit(
                    f"Installed verification did not pass the configured stages from {artifact.name}"
                )
            report = results["tests"]["evidence"]
            count = sum(report["counts"].values())
            if not (
                report["schema"] == 1
                and report["passed"]
                and count > 0
                and count == len(report["test_ids"])
            ):
                raise SystemExit(
                    f"Installed runner did not complete its test suite from {artifact.name}"
                )
            print(f"Peaches verified its source and completed {count} tests from {artifact.name}", flush=True)
            native = outside / "native"
            native.mkdir()
            (native / "test_sample.py").write_bytes(
                b"from peaches.testing import parametrize\n"
                b"@parametrize('value', [1, 2])\n"
                b"def test_file(tmp_path, value):\n"
                b"    path = tmp_path / 'value.txt'\n"
                b"    path.write_text(str(value), encoding='utf-8')\n"
                b"    assert path.read_text(encoding='utf-8') == str(value)\n"
            )
            native_run = run(
                [
                    str(entry_point),
                    "test",
                    str(native),
                    "--backend",
                    "native",
                    "--json",
                ],
                outside,
                capture_output=True,
            )
            if json.loads(native_run.stdout)["counts"]["passed"] != 2:
                raise SystemExit(
                    f"Installed native runner did not complete both parameter cases from {artifact.name}"
                )
            run([str(entry_point), "check", str(ROOT / "src")], outside)
            example = outside / "loop.py"
            example.write_bytes(b"for i in [n for n in items]: pass\n")
            advice = run(
                [str(entry_point), "advise", "--json", example.name],
                outside,
                capture_output=True,
            )
            expected = json.loads((ROOT / "docs" / "advice-v1.json").read_bytes())
            if json.loads(advice.stdout) != expected:
                raise SystemExit(
                    f"Unexpected installed advice report from {artifact.name}"
                )
            project = outside / "pyproject.toml"
            project.write_text(
                '[project]\nrequires-python = ">=3.10"\n'
                'dependencies = ["parse-py3>=0.1.0,<0.2"]\n',
                encoding="utf-8",
            )
            example.write_text(
                "from typing import Self, Optional\ntype Number = int\n",
                encoding="utf-8",
            )
            compatibility = run(
                [str(entry_point), "advise", "--config", project.name, "--json", example.name],
                outside,
                capture_output=True,
            )
            report = json.loads(compatibility.stdout)
            source, metadata = report["files"]
            if not report["passed"] or (
                {item["code"] for item in source["assessments"]} != {"PCH202", "PCH203", "PCH204"}
                or metadata["path"] != project.name
                or [item["code"] for item in metadata["assessments"]] != ["PCH205"]
            ):
                raise SystemExit(f"Unexpected Python compatibility advice from {artifact.name}")
            run(["uv", "pip", "check", "--python", str(python)], outside)


if __name__ == "__main__":
    main()
