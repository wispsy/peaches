"""Check Python source or inspect its statically visible imports."""

import argparse
import json
import sys
from dataclasses import asdict

from .checker import check


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="peaches", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("check", "Check Python syntax"),
        ("inspect", "Inspect Python import sites"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("paths", nargs="*", default=["."])
        command.add_argument("--json", action="store_true", help="Emit schema-1 JSON")
    args = parser.parse_args(argv)
    try:
        result = check(args.paths)
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 2
    if args.json:
        payload = {
            "schema": 1,
            "passed": result.passed,
            "files": asdict(result)["files"],
        }
        sys.stdout.buffer.write(
            (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        )
    else:
        for file in result.files:
            for diagnostic in file.diagnostics:
                position = diagnostic.span.start
                print(
                    f"{file.path}:{position.line}:{position.byte_column + 1}: "
                    f"{diagnostic.code} {diagnostic.message}"
                )
            if args.command == "inspect":
                for site in file.imports:
                    names = ", ".join(
                        f"{alias.name} as {alias.asname}"
                        if alias.asname
                        else alias.name
                        for alias in site.names
                    )
                    prefix = (
                        f"from {'.' * site.level}{site.module or ''} "
                        if site.kind == "from"
                        else ""
                    )
                    print(f"{file.path}:{site.span.start.line}: {prefix}import {names}")
        if args.command == "check" and result.passed:
            print(f"Checked {len(result.files)} Python file(s).")
    return 0 if result.passed else 1
