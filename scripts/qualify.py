"""Qualify the installed wheel and sdist against the pinned parser source."""

import os
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(command, cwd):
    subprocess.run(command, cwd=cwd, check=True, timeout=180)


def main():
    artifacts = Path(sys.argv[1]).resolve()
    source = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["uv"][
        "sources"
    ]["parse-py3"]
    parser = f"parse-py3 @ git+{source['git']}@{source['rev']}"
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
                    parser,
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
            run(["uv", "pip", "check", "--python", str(python)], outside)


if __name__ == "__main__":
    main()
