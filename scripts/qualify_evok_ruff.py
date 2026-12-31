"""Compare installed Peaches with Evok's root Ruff policy."""

import argparse
import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
import tokenize
from pathlib import Path

from peaches.async_rules import ASYNC_RULES
from peaches.builtins import RULE_CATALOG

RUFF_VERSION = "ruff 0.17.6"
PYTHON_SUFFIXES = {".py", ".pyi"}
RULE_CODE = re.compile(r"[A-Z]+[0-9]+")
PYTHON_PARTIAL_MAPPINGS = {"W291": "PCH001"}
PARTIAL_MAPPINGS = {**PYTHON_PARTIAL_MAPPINGS, "RUF200": "RUF200"}
RUFF_CODES = {native: reference for reference, native in PYTHON_PARTIAL_MAPPINGS.items()}


def coverage(enabled, files, include=()):
    """Classify support from the installed catalog, independently of observed parity."""
    codes = {rule.code for rule in RULE_CATALOG}
    if missing := set(PARTIAL_MAPPINGS.values()) - codes:
        raise ValueError(f"Partial mappings missing from Peaches: {sorted(missing)}")
    implemented = {code for code in codes if not code.startswith("PCH")}
    direct_codes = implemented - PARTIAL_MAPPINGS.keys()
    direct = sorted(enabled & direct_codes)
    partial = sorted(enabled & PARTIAL_MAPPINGS.keys())
    missing = sorted(enabled - implemented - PARTIAL_MAPPINGS.keys())
    return {
        "implemented_rules": sorted(implemented),
        "active_implemented_rules": direct,
        "active_bounded_async_rules": sorted(enabled & {rule.code for rule in ASYNC_RULES}),
        "active_partial_rules": {code: PARTIAL_MAPPINGS[code] for code in partial},
        "active_missing_rules": missing,
        "active_pyflakes_rules": sorted(code for code in enabled if re.fullmatch(r"F[0-9]+", code)),
        "outside_active_policy": sorted(implemented - enabled),
        "reference_include": sorted(include),
        "python_files": sorted(path for path in files if Path(path).suffix in PYTHON_SUFFIXES),
        "other_reference_files": sorted(path for path in files if Path(path).suffix not in PYTHON_SUFFIXES),
    }


def snapshot_coverage(path):
    snapshot = json.loads(path.read_bytes())
    if snapshot["reference"] != RUFF_VERSION:
        raise ValueError(f"Expected snapshot reference {RUFF_VERSION}")
    enabled = snapshot["enabled_rules"]
    if (
        not isinstance(enabled, list) or not enabled
        or any(not isinstance(code, str) or not RULE_CODE.fullmatch(code) for code in enabled)
        or len(set(enabled)) != len(enabled)
    ):
        raise ValueError("Expected distinct enabled Ruff rule codes")
    return {
        "reference": snapshot["reference"],
        "revision": snapshot["evok_revision"],
        **coverage(set(enabled), snapshot["discovered_files"], snapshot["settings"]["file_resolver.include"]),
    }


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


def reference_policy(root, ruff):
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
    reference_files = {
        relative(root, path) for path in run([*command, "--show-files", "."], root).splitlines()
    }
    return command, settings, enabled, reference_files


def write_snapshot(root, ruff):
    root = root.resolve()
    if run(["git", "status", "--porcelain", "--untracked-files=all"], root):
        raise ValueError("An Evok snapshot requires a clean checkout")
    command, settings, enabled, files = reference_policy(root, ruff)
    list_settings = (
        "file_resolver.exclude", "file_resolver.extend_exclude", "file_resolver.include", "file_resolver.extend_include",
    )
    resolved = {}
    for key in list_settings:
        match = re.search(rf"^{re.escape(key)} = \[(.*?)\]", settings, re.MULTILINE | re.DOTALL)
        if match is None:
            raise ValueError(f"Missing Ruff setting {key}")
        resolved[key] = re.findall(r'"([^"\n]*)"', match[1])
    for key in (
        "file_resolver.force_exclude", "file_resolver.respect_gitignore", "linter.per_file_ignores",
        "linter.per_file_target_version", "linter.line_length",
    ):
        resolved[key] = json.loads(setting(settings, key))
    key = "linter.unresolved_target_version"
    resolved[key] = setting(settings, key)
    findings = json.loads(run([*command, "--output-format", "json", "."], root, (0, 1)))
    suppressions = []
    for path in sorted(files):
        if Path(path).suffix in PYTHON_SUFFIXES:
            with tokenize.open(root / path) as stream:
                suppressions.extend(
                    {"path": path, "line": token.start[0], "comment": token.string}
                    for token in tokenize.generate_tokens(stream.readline)
                    if token.type == tokenize.COMMENT and re.search(r"\bnoqa\b", token.string, re.IGNORECASE)
                )
    return {
        "evok_revision": run(["git", "rev-parse", "HEAD"], root).strip(),
        "reference": RUFF_VERSION, "settings_path": "pyproject.toml", "ci_command": "ruff check .",
        "settings": resolved, "enabled_rules": sorted(enabled), "discovered_files": sorted(files),
        "findings": [{**item, "filename": relative(root, item["filename"])} for item in findings],
        "source_suppressions": suppressions,
    }


def audit(root, ruff):
    root = root.resolve()
    command, settings, enabled, reference_files = reference_policy(root, ruff)
    target = setting(settings, "linter.unresolved_target_version")
    if not re.fullmatch(r"3\.\d+", target):
        raise ValueError(f"Unsupported Ruff target version {target}")
    if any(setting(settings, f"linter.{name}") != "{}" for name in (
        "per_file_ignores", "per_file_target_version",
    )):
        raise ValueError("The Evok comparison requires a single effective rule set")
    inventory = coverage(enabled, reference_files)
    overlap = set(inventory["active_implemented_rules"]) | (
        enabled & PYTHON_PARTIAL_MAPPINGS.keys()
    )
    if not overlap:
        raise ValueError("The Evok policy has no selected Peaches rules to compare")
    python_files = set(inventory["python_files"])
    reference = json.loads(run([*command, "--output-format", "json", "."], root, (0, 1)))
    expected = sorted(
        (relative(root, item["filename"]), item["code"], item["location"]["row"], item["location"]["column"])
        for item in reference if item["code"] in overlap
    )

    # Keep the comparison configuration scoped to this invocation.
    with tempfile.TemporaryDirectory(dir=root, prefix=".peaches-ruff-") as directory:
        config = Path(directory) / "peaches.toml"
        select = [PYTHON_PARTIAL_MAPPINGS.get(code, code) for code in sorted(overlap)]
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
        "reference": RUFF_VERSION,
        "target_version": target,
        "enabled_rules": sorted(enabled),
        "compared_rules": sorted(overlap),
        "uncompared_rules": sorted(enabled - overlap),
        "python_files": sorted(python_files),
        "other_ruff_files": inventory["other_reference_files"],
        "coverage": inventory,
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
    """Exercise shared Python and project syntax findings in isolation."""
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
        lint_config = root / "peaches.toml"
        lint_config.write_text('[tool.peaches.lint]\nselect = ["RUF200"]\n', encoding="utf-8")
        project_path = package / "pyproject.toml"
        lint_report = json.loads(run([
            sys.executable, "-I", "-m", "peaches", "lint", "--config", str(lint_config),
            "--json", str(project_path.relative_to(root)),
        ], root, (1,)))
        project_file, = lint_report["files"]
        report["peaches_project_findings"] = [
            (Path(project_file["path"]).as_posix(), item["code"], item["span"]["start"]["line"])
            for item in project_file["diagnostics"]
        ]
    if (
        report["python_files"] != ["sample.py"]
        or {code for _, code, _, _ in report["ruff_overlap_findings"]} != {
            "E722", "F401", "F541", "F601", "F602", "F631", "F632", "F634", "F821", "F901",
        }
        or report["other_ruff_findings"] != [("package/pyproject.toml", "RUF200", 1)]
        or report["peaches_project_findings"] != report["other_ruff_findings"]
    ):
        raise ValueError("Unexpected Ruff policy control results")
    return report


def metadata_controls(ruff):
    """Check shared metadata defects and deliberate specification differences."""
    base = '[project]\nname = "sample"\nversion = "1"\n'
    fixtures = {
        "tool_only": ("[tool.example]\nflag = true\n", False, set()),
        "dynamic_version": (
            '[project]\nname = "sample"\ndynamic = ["version"]\n', False, set(),
        ),
        "missing_name": ('[project]\nversion = "1"\n', True, {"project.name"}),
        "invalid_version": (
            '[project]\nname = "sample"\nversion = "bad"\n', True, {"project.version"},
        ),
        "invalid_python_specifier": (
            base + 'requires-python = "3.12"\n', True, {"project.requires-python"},
        ),
        "invalid_requirement": (
            base + 'dependencies = ["package => 1"]\n', True, {"project.dependencies"},
        ),
        "invalid_contact": (base + 'authors = ["person"]\n', True, {"project.authors"}),
        "invalid_build": (
            '[build-system]\nbuild-backend = "example"\n', True, {"build-system.requires"},
        ),
        "static_dynamic_version": (base + 'dynamic = ["version"]\n', False, {"project.version"}),
        "static_dynamic_extendable": (
            base + 'dynamic = ["dependencies"]\ndependencies = ["package>=1"]\n', False, set(),
        ),
        "unknown_group_include": (
            base + '[dependency-groups]\ndev = [{include-group = "unknown"}]\n',
            False, {"dependency-groups.dev"},
        ),
        "invalid_spdx": (base + 'license = "fictitious-license"\n', False, {"project.license"}),
        "invalid_entry_point": (
            base + '[project.scripts]\nhello = "module:one:two"\n', False, {"project.scripts.hello"},
        ),
    }
    results = []
    with tempfile.TemporaryDirectory(prefix="peaches-metadata-controls-") as directory:
        root = Path(directory)
        if run([ruff, "--version"], root).strip() != RUFF_VERSION:
            raise ValueError(f"Expected {RUFF_VERSION}")
        config = root / "peaches.toml"
        config.write_text('[tool.peaches.lint]\nselect = ["RUF200"]\n', encoding="utf-8")
        for name, (source, ruff_finding, fields) in fixtures.items():
            project = root / "pyproject.toml"
            project.write_bytes(source.encode("utf-8"))
            reference = json.loads(run([
                ruff, "check", "--isolated", "--no-cache", "--select", "RUF200",
                "--output-format", "json", project.name,
            ], root, (int(ruff_finding),)))
            report = json.loads(run([
                sys.executable, "-I", "-m", "peaches", "lint", "--config", str(config),
                "--json", project.name,
            ], root, (int(bool(fields)),)))
            file, = report["files"]
            diagnostics = file["diagnostics"]
            observed = {
                item["message"].removeprefix("Invalid pyproject.toml: ").partition(":")[0]
                for item in diagnostics
            }
            keys = {}
            for field in fields:
                key = field.rsplit(".", 1)[-1]
                if name in {"missing_name", "invalid_build"}:
                    key = field.split(".", 1)[0]
                start = source.index(key)
                keys[field] = (source.count("\n", 0, start) + 1, start, start + len(key))
            spans = {
                item["message"].split(": ")[1]: (
                    item["span"]["start"]["line"], item["span"]["start"]["byte_offset"],
                    item["span"]["end"]["byte_offset"],
                )
                for item in diagnostics
            }
            if (
                bool(reference) != ruff_finding or any(item["code"] != "RUF200" for item in reference)
                or file["path"] != project.name or observed != fields
                or spans != keys or any(item["code"] != "RUF200" for item in diagnostics)
            ):
                raise ValueError(f"{name}: Ruff {reference}, Peaches {diagnostics}")
            results.append({"fixture": name, "ruff_findings": len(reference), "peaches_fields": sorted(observed)})
    return {"reference": RUFF_VERSION, "fixtures": results}


def project_inputs(checkout, *, profile=None):
    """Check both Evok projects and inject syntax defects into the committed tree."""
    projects = ("pyproject.toml", "packages/evok-build/pyproject.toml")
    python_paths = ("src", "packages/evok-build/src", "tests")
    checkout = checkout.resolve()
    revision = run(["git", "rev-parse", "HEAD"], checkout).strip()
    archive = subprocess.check_output(["git", "archive", revision], cwd=checkout, timeout=30)
    selector = ("--profile", profile) if profile else ("--rule", "RUF200")
    command = [sys.executable, "-I", "-m", "peaches", "lint", *selector, "--json"]

    with tempfile.TemporaryDirectory(prefix="peaches-evok-projects-") as directory:
        root = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(archive)) as snapshot:
            snapshot.extractall(root, filter="data")

        def verify(expected=None):
            expected = expected or {}
            report = json.loads(run([
                *command, "--isolated", *python_paths, *projects,
            ], root, (int(bool(expected)),)))
            files = {file["path"]: file["diagnostics"] for file in report["files"]}
            if set(projects) != {path for path in files if Path(path).name == "pyproject.toml"}:
                raise ValueError("The Evok gate must include both project files")
            if any(not any(Path(path).is_relative_to(source) for path in files) for source in python_paths):
                raise ValueError("The Evok gate must include all Python directories")
            observed = {path: [item["code"] for item in items] for path, items in files.items() if items}
            if observed != expected:
                raise ValueError(f"Unexpected lint findings: {observed}")
            return len(files)

        count = verify()
        defects = []
        for project in projects:
            path = root / project
            original = path.read_bytes()
            path.write_bytes(b"[project")
            verify({project: ["RUF200"]})
            if project == projects[0]:
                active = subprocess.run([*command, *projects], cwd=root, capture_output=True, timeout=30)
                if active.returncode != 2 or active.stdout or not active.stderr:
                    raise ValueError("Invalid active configuration must fail with exit 2 and stderr")
            path.write_bytes(original)
            defects.append(project)
        if profile:
            control = "src/core_v2_control.py"
            (root / control).write_bytes(b"print(undefined_name)\n")
            verify({control: ["F821"]})
            defects.append(control)
    return {"revision": revision, "files": count, "projects": projects, "injected_defects": defects}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evok", nargs="?", type=Path, help="Evok source checkout")
    parser.add_argument("--ruff", default="ruff")
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--project-inputs", type=Path, help="Verify the Evok project inputs and failure exits")
    options.add_argument("--metadata", action="store_true", help="Compare static project metadata")
    options.add_argument("--controls", action="store_true", help="Use a disposable comparison fixture")
    options.add_argument("--inventory", type=Path, help="Classify a recorded Ruff policy without executing Ruff")
    options.add_argument("--snapshot", type=Path, help="Record Ruff policy for a clean Evok checkout")
    args = parser.parse_args()
    if sum((args.evok is not None, args.controls, args.metadata, args.inventory is not None,
            args.project_inputs is not None, args.snapshot is not None)) != 1:
        parser.error("Select an Evok checkout or exactly one comparison mode")
    if args.snapshot is not None:
        print(json.dumps(write_snapshot(args.snapshot, args.ruff), indent=2))
        return 0
    if args.project_inputs is not None:
        print(json.dumps(project_inputs(args.project_inputs), indent=2))
        return 0
    if args.metadata:
        print(json.dumps(metadata_controls(args.ruff), indent=2, sort_keys=True))
        return 0
    if args.inventory is not None:
        print(json.dumps(snapshot_coverage(args.inventory), indent=2, sort_keys=True))
        return 0
    report = controls(args.ruff) if args.controls else audit(args.evok, args.ruff)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if matches(report) else 1


if __name__ == "__main__":
    sys.exit(main())
