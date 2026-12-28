"""Compare installed Peaches with Evok's root Ruff policy."""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

RUFF_VERSION = "ruff 0.17.6"
PYTHON_SUFFIXES = {".py", ".pyi"}
SUPPORTED = {"E402", "E701", "E702", "E703", "E722", "E731", "F401", "F403", "F405", "F541",
             "F601", "F602", "F631", "F632", "F634", "F811", "F821", "F822", "F823", "F841", "F842", "F901", "W291"}
RUFF_CODES = {"PCH001": "W291"}


def run(command, root, statuses=(0,)):
    result = subprocess.run(command, cwd=root, capture_output=True, check=False, timeout=90)
    if result.returncode not in statuses:
        raise ValueError(result.stderr.decode("utf-8", "replace").strip() or str(command))
    return result.stdout.decode("utf-8")


def relative(root, path):
    return (root / path).resolve().relative_to(root).as_posix()


def setting(settings, name):
    match = re.search(rf"^{re.escape(name)} = (.+)$", settings, re.MULTILINE)
    if match is None:
        raise ValueError(f"Missing Ruff setting {name}")
    return match[1]


def audit(root, ruff):
    root = root.resolve()
    version = run([ruff, "--version"], root).strip()
    if version != RUFF_VERSION:
        raise ValueError(f"Expected {RUFF_VERSION}, got {version}")
    command = [ruff, "check", "--config", "pyproject.toml", "--no-cache"]
    settings = run([*command, "--show-settings", "pyproject.toml"], root)
    _, separator, rules = settings.partition("linter.rules.enabled = [\n")
    rule_rows, end, _ = rules.partition("\n]")
    if not separator or not end:
        raise ValueError("Missing enabled Ruff rules")
    enabled = set(re.findall(r"\(([A-Z]+\d+)\),?$", rule_rows, re.MULTILINE))
    if not enabled:
        raise ValueError("Empty Ruff rule inventory")
    target = setting(settings, "linter.unresolved_target_version")
    if not re.fullmatch(r"3\.\d+", target):
        raise ValueError(f"Unsupported Ruff target version {target}")
    if any(setting(settings, f"linter.{name}") != "{}" for name in (
        "per_file_ignores", "per_file_target_version",
    )):
        raise ValueError("The Evok comparison requires a single effective rule set")
    overlap = enabled & SUPPORTED
    if not overlap:
        raise ValueError("The Evok policy has no selected Peaches rules to compare")
    reference_files = {
        relative(root, path) for path in run([*command, "--show-files", "."], root).splitlines()
    }
    python_files = {path for path in reference_files if Path(path).suffix in PYTHON_SUFFIXES}
    reference = json.loads(run([*command, "--output-format", "json", "."], root, (0, 1)))
    expected = sorted(
        (relative(root, item["filename"]), item["code"], item["location"]["row"], item["location"]["column"])
        for item in reference if item["code"] in overlap
    )

    # Keep the comparison configuration scoped to this invocation.
    with tempfile.TemporaryDirectory(dir=root, prefix=".peaches-ruff-") as directory:
        config = Path(directory) / "peaches.toml"
        select = [("PCH001" if code == "W291" else code) for code in sorted(overlap)]
        respect = setting(settings, "file_resolver.respect_gitignore")
        force = setting(settings, "file_resolver.force_exclude")
        config.write_text(
            '[tool.peaches]\nsource-roots = [".."]\n'
            f'respect-gitignore = {respect}\nforce-exclude = {force}\n'
            f'[tool.peaches.lint]\nselect = {json.dumps(select)}\n', encoding="utf-8",
        )
        actual = json.loads(run([
            sys.executable, "-I", "-m", "peaches", "lint", "--config", str(config),
            "--target-version", target, "--json", ".",
        ], root, (0, 1)))

    files = {relative(root, file["path"]): file["diagnostics"] for file in actual["files"]}
    observed = []
    for path, diagnostics in files.items():
        if not diagnostics:
            continue
        lines = (root / path).read_bytes().splitlines()
        for diagnostic in diagnostics:
            start = diagnostic["span"]["start"]
            row = start["line"]
            line = lines[row - 1] if row <= len(lines) else b""
            column = len(line[:start["byte_column"]].decode("utf-8", errors="replace")) + 1
            code = RUFF_CODES.get(diagnostic["code"], diagnostic["code"])
            observed.append((path, code, row, column))
    return {
        "revision": run(["git", "rev-parse", "HEAD"], root).strip(),
        "tree_clean": not run(["git", "status", "--porcelain", "--untracked-files=all"], root),
        "reference": version,
        "target_version": target,
        "enabled_rules": sorted(enabled),
        "compared_rules": sorted(overlap),
        "uncompared_rules": sorted(enabled - overlap),
        "python_files": sorted(python_files),
        "other_ruff_files": sorted(reference_files - python_files),
        "missing_python_files": sorted(python_files - files.keys()),
        "extra_python_files": sorted(files.keys() - python_files),
        "ruff_overlap_findings": expected,
        "peaches_findings": sorted(observed),
        "other_ruff_findings": [
            (relative(root, item["filename"]), item["code"], item["location"]["row"])
            for item in reference if item["code"] not in overlap
        ],
    }


def matches(report):
    return (
        not report["missing_python_files"] and not report["extra_python_files"]
        and report["ruff_overlap_findings"] == report["peaches_findings"]
    )


def controls(ruff):
    """Exercise shared findings and a Ruff-only TOML finding in isolation."""
    with tempfile.TemporaryDirectory(prefix="peaches-ruff-controls-") as directory:
        root = Path(directory)
        run(["git", "init", "-q"], root)
        (root / "pyproject.toml").write_text(
            '[tool.ruff]\ntarget-version = "py311"\n'
            '[tool.ruff.lint]\n'
            'select = ["E722", "F401", "F541", "F601", "F602", "F631", "F632", "F634", "F821", "F901", "RUF200"]\n',
            encoding="utf-8",
        )
        (root / ".gitignore").write_text("ignored.py\n", encoding="utf-8")
        (root / "ignored.py").write_text("print(ignored)\n", encoding="utf-8")
        (root / "sample.py").write_text(
            'import os\nprint("café", missing)\nprint(hidden)  # noqa: F821\n'
            'try:\n    run()  # noqa: F821\nexcept:\n    pass\n'
            'if ("café", False):\n    assert (False,)\n'
            'print(f"café", "café" is object())\n'
            'key = object()\nprint({key: 1, key: 2, True: 3, 1: 4})\n'
            'raise NotImplemented\n', encoding="utf-8",
        )
        package = root / "package"
        package.mkdir()
        (package / "pyproject.toml").write_text("[invalid\n", encoding="utf-8")
        run(["git", "add", "."], root)
        run([
            "git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "-c", "commit.gpgsign=false", "commit", "-qm", "Add lint controls",
        ], root)
        report = audit(root, ruff)
    if (
        report["python_files"] != ["sample.py"]
        or {code for _, code, _, _ in report["ruff_overlap_findings"]} != {
            "E722", "F401", "F541", "F601", "F602", "F631", "F632", "F634", "F821", "F901",
        }
        or {code for _, code, _ in report["other_ruff_findings"]} != {"RUF200"}
    ):
        raise ValueError("Unexpected Ruff policy control results")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evok", nargs="?", type=Path, help="Evok source checkout")
    parser.add_argument("--ruff", default="ruff")
    parser.add_argument("--controls", action="store_true", help="Use a disposable comparison fixture")
    args = parser.parse_args()
    if (args.evok is None) == (not args.controls):
        parser.error("Select an Evok checkout or --controls")
    report = controls(args.ruff) if args.controls else audit(args.evok, args.ruff)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if matches(report) else 1


if __name__ == "__main__":
    sys.exit(main())
