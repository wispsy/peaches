"""Qualify the wheel and sdist in clean environments."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(command, cwd, *, capture_output=False):
    return subprocess.run(
        command, cwd=cwd, check=True, timeout=180, capture_output=capture_output
    )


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
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    str(ROOT / "tests"),
                    "-v",
                ],
                outside,
            )
            entry_point = python.with_name(
                "peaches.exe" if os.name == "nt" else "peaches"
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
            run(["uv", "pip", "check", "--python", str(python)], outside)


if __name__ == "__main__":
    main()
