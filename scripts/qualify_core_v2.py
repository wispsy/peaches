"""Qualify the installed Wispsy Core v2 roster against pinned Ruff."""

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from qualify_evok_ruff import RUFF_VERSION, project_inputs

PROFILE = "wispsy-core-v2"
CLI = (sys.executable, "-I", "-W", "ignore::SyntaxWarning", "-m", "peaches")

# The third field is a nearby passing control. The full profile runs even
# when the injection is designed to isolate a single rule.
CASES = {
    "B006": ("def f(items=[]): ...\n", "def f(items=()): ...\n"),
    "B039": (
        "from contextvars import ContextVar\nslot = ContextVar('slot', default=[])\n",
        "from contextvars import ContextVar\nslot = ContextVar('slot', default=())\n",
    ),
    "E722": (
        "try:\n    int('x')\nexcept:\n    print('error')\n",
        "try:\n    int('x')\nexcept ValueError:\n    print('error')\n",
    ),
    "F401": ("import json\n", "import json\nprint(json.dumps(1))\n"),
    "F403": ("from module import *\n", "from module import name as name\n"),
    "F405": ("from module import *  # noqa: F403\nprint(value)\n", "from module import value\nprint(value)\n"),
    "F541": ("print(f'café')\n", "value = 'café'\nprint(f'{value}')\n"),
    "F601": ("print({1: 'a', 1: 'b'})\n", "print({1: 'a', 2: 'b'})\n"),
    "F602": ("key = 'a'\nprint({key: 1, key: 2})\n", "key = 'a'\nprint({key: 1, 'b': 2})\n"),
    "F631": ("assert (False,)\n", "assert False\n"),
    "F632": ("def f(value):\n    return value is 'café'\n", "def f(value):\n    return value == 'café'\n"),
    "F634": ("if (False,):\n    print(1)\n", "if False:\n    print(1)\n"),
    "F811": ("import json\nimport json\nprint(json)\n", "import json\nprint(json)\n"),
    "F821": ("print(missing)\n", "missing = 1\nprint(missing)\n"),
    "F822": ("__all__ = ['missing']\n", "missing = 1\n__all__ = ['missing']\n"),
    "F823": (
        "value = 1\ndef f():\n    print(value)\n    value = 2\n    return value\n",
        "value = 1\ndef f():\n    value = 2\n    print(value)\n    return value\n",
    ),
    "F841": ("def f():\n    value = 1\n    return 2\n", "def f():\n    value = 1\n    return value\n"),
    "F842": ("def f():\n    value: int\n    return 2\n", "def f():\n    value: int = 2\n    return value\n"),
    "F901": ("raise NotImplemented\n", "raise NotImplementedError\n"),
    "PCH001": ("print('café')  \n", "print('café')\n"),
    "RUF200": ("[project\n", "[project]\nname = 'valid'\nversion = '1'\n"),
    "S110": ("try:\n    int('x')\nexcept Exception:\n    pass\n", "try:\n    int('x')\nexcept ValueError:\n    pass\n"),
    "S112": (
        "for item in ():\n    try:\n        int(item)\n    except Exception:\n        continue\n",
        "for item in ():\n    try:\n        int(item)\n    except ValueError:\n        continue\n",
    ),
}


def invoke(command, root):
    result = subprocess.run(command, cwd=root, capture_output=True, timeout=60)
    if result.returncode not in (0, 1) or result.stderr:
        raise ValueError(f"{command}: exit {result.returncode}: {result.stderr.decode('utf-8', 'replace')}")
    return {"exit": result.returncode, "report": json.loads(result.stdout)}


def candidate(root, path):
    result = invoke((*CLI, "lint", "--isolated", "--profile", PROFILE, "--target-version", "3.12", "--json", path),
                    root)
    report = result["report"]
    if (report["schema"], report["passed"], [file["path"] for file in report["files"]]) != (
        2, result["exit"] == 0, [path],
    ):
        raise ValueError(f"Unexpected candidate report for {path}: {report}")
    return result


def positions(findings, source):
    lines = source.split("\n")
    result = []
    for item in findings:
        start = item["span"]["start"]
        line = lines[start["line"] - 1].encode()
        result.append((start["line"], 1 + len(line[:start["byte_column"]].decode())))
    return result


def qualify(root, ruff):
    inventory = invoke((*CLI, "rules", "--profile", PROFILE), root)["report"]
    active = {item["code"]: item["severity"] for item in inventory["rules"] if item["enabled"]}
    if inventory["profile"] != PROFILE or active != dict.fromkeys(CASES, "error"):
        raise ValueError(f"Unexpected roster or severity: {active}")
    results = {}
    for code, (defect, passing) in CASES.items():
        reference_code = "W291" if code == "PCH001" else code
        reference = (
            ruff, "check", "--isolated", "--no-cache", "--target-version", "py312",
            "--select", reference_code, "--output-format", "json",
        )
        path = "pyproject.toml" if code == "RUF200" else "sample.pyi" if code == "F401" else "sample.py"
        results[code] = {}
        for label, source, status in (("defect", defect, 1), ("passing", passing, 0)):
            (root / path).write_bytes(source.encode("utf-8"))
            native = candidate(root, path)
            comparison = invoke((*reference, path), root)
            findings = native["report"]["files"][0]["diagnostics"]
            ruff_findings = comparison["report"]
            observed = [(item["code"], item["severity"]) for item in findings]
            reference_codes = [item["code"] for item in ruff_findings]
            if (native["exit"], comparison["exit"], observed, reference_codes) != (
                status, status, [(code, "error")] * status, [reference_code] * status,
            ):
                raise ValueError(f"{code} {label}: unexpected findings: {native}, {comparison}")
            ruff_positions = [(item["location"]["row"], item["location"]["column"]) for item in ruff_findings]
            # RUF200 uses parser-native coordinates. Both raw spans are kept.
            if code != "RUF200" and positions(findings, source) != ruff_positions:
                raise ValueError(f"{code}: starting locations differ: {native}, {comparison}")
            results[code][label] = {"peaches": native, "ruff": comparison}

    (root / "sample.py").write_bytes(b"print(missing)  # noqa: F821\n")
    suppressed = candidate(root, "sample.py")
    file = suppressed["report"]["files"][0]
    if suppressed["exit"] or [item["code"] for item in file["suppressed"]] != ["F821"]:
        raise ValueError(f"Expected a visible suppression record: {suppressed}")
    difference = "try:\n    int('x')\nexcept:\n    raise\n"
    (root / "sample.py").write_bytes(difference.encode())
    native = candidate(root, "sample.py")
    comparison = invoke((ruff, "check", "--isolated", "--no-cache", "--select", "E722",
                         "--output-format", "json", "sample.py"), root)
    codes = [item["code"] for item in native["report"]["files"][0]["diagnostics"]]
    if (native["exit"], codes, comparison["exit"], comparison["report"]) != (1, ["E722"], 0, []):
        raise ValueError(f"Unexpected bare re-raise disposition: {native}, {comparison}")
    return {"schema": 1, "profile": PROFILE, "reference": RUFF_VERSION, "rules": results,
            "suppression": suppressed, "bare_reraise": {"peaches": native, "ruff": comparison}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ruff", default="ruff")
    parser.add_argument("--evok", type=Path, help="Qualify the gate and broad audit on a pinned Evok checkout")
    args = parser.parse_args()
    if subprocess.check_output([args.ruff, "--version"], text=True).strip() != RUFF_VERSION:
        parser.error(f"Expected {RUFF_VERSION}")
    with tempfile.TemporaryDirectory(prefix="peaches-core-") as temp:
        results = qualify(Path(temp), args.ruff)
    if args.evok:
        if subprocess.check_output(["git", "status", "--porcelain"], cwd=args.evok).strip():
            parser.error("Expected a clean Evok checkout")
        consumer = project_inputs(args.evok, profile=PROFILE)
        broad_audit = invoke((args.ruff, "check", "--config", "pyproject.toml", "--no-cache",
                              "--output-format", "json", "."), args.evok)
        if broad_audit["exit"] or broad_audit["report"]:
            raise ValueError(f"Broad Ruff audit failed: {broad_audit}")
        results["evok"] = {**consumer, "broad_audit": broad_audit}
    print(json.dumps(results, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
