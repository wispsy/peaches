"""Verify Python source, assess implementation choices, and run tests."""

import argparse
import json
import sys

from .advice import AdviceReport, AdvisoryError, advise
from .builtins import RULE_CATALOG
from .checker import check
from .discovery import target_minor
from .edits import preview_fixes
from .policy import check_architecture
from .rules import RuleError, lint, load_rule, rule_inventory
from .testing.cli import configure_test_command, run_test_command
from .verification import verify


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="peaches", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("check", "Check Python syntax"),
        ("inspect", "Inspect Python import sites"),
        ("lint", "Run lint rules on Python and selected project files"),
        ("arch", "Check dependency boundaries and import cycles"),
        ("fix", "Preview or apply validated source edits"),
        ("advise", "Assess implementation trade-offs"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("paths", nargs="*")
        if name in ("lint", "fix"):
            command.add_argument(
                "--rule",
                action="append",
                help="Built-in identifier or trusted module:attribute",
            )
        if name == "lint":
            command.add_argument("--profile", help="Versioned verification profile")
            command.add_argument("--stdin-filename", help="Apply lint settings for this filename when reading -")
        configuration = command
        if name == "lint":
            configuration = command.add_mutually_exclusive_group()
            configuration.add_argument("--isolated", action="store_true", help="Ignore the local TOML configuration")
        configuration.add_argument("--config", help="Read [tool.peaches] from this TOML file")
        command.add_argument("--source-root", action="append", help="Source directory")
        command.add_argument(
            "--exclude", action="append", help="Directory-relative glob"
        )
        command.add_argument(
            "--target-version", help="Approximate Python grammar, e.g. 3.12"
        )
        if name == "fix":
            command.add_argument(
                "--apply", action="store_true", help="Write validated edits"
            )
            command.add_argument(
                "--unsafe", action="store_true", help="Include unsafe edits"
            )
            continue
        if name == "advise":
            command.add_argument(
                "--preview", action="store_true", help="Validate and show conditional alternatives as diffs",
            )
        output = command.add_mutually_exclusive_group()
        output.add_argument(
            "--json",
            action="store_true",
            help=f"Emit schema-{2 if name in ('lint', 'arch') else 1} JSON",
        )
        output.add_argument(
            "--json-schema",
            type=int,
            choices=(1,) if name == "advise" else (1, 2),
            help="Emit the selected JSON schema",
        )
    inventory = commands.add_parser("rules", help="Show effective rule availability as JSON")
    inventory.add_argument("--profile")
    inventory.add_argument("--config")
    inventory.add_argument("--path", help="Apply configured ignores for this file")
    inventory.add_argument("--rule", action="append", default=[], help="Inspect an additional rule identifier")
    verification = commands.add_parser("verify", help="Run configured verification stages")
    verification.add_argument("--config", help="Read [tool.peaches] from this TOML file")
    verification.add_argument("--json", action="store_true", help="Emit the schema-1 verification report")
    configure_test_command(
        commands.add_parser("test", help="Discover or run trusted Python tests")
    )
    args = parser.parse_args(argv)
    if args.command == "test":
        return run_test_command(args)
    try:
        if args.command == "verify":
            report = verify(config=args.config)
            if args.json:
                print(json.dumps(report.to_dict()))
            else:
                for stage in report.stages:
                    print(f"{stage.name}: {stage.outcome} ({stage.duration_seconds:.3f}s)")
                    if problem := stage.evidence.get("problem"):
                        print(f"  {problem}")
                    if measurement := stage.evidence.get("measurement"):
                        print(f"  {measurement['percent']:.2f}% line coverage")
                    if status := stage.evidence.get("status"):
                        if detail := status["detail"]:
                            print(f"  {detail}")
                    for event in stage.evidence.get("events", ()):
                        if event["outcome"] in ("failure", "error", "unexpected_success"):
                            print(f"  {event['outcome']}: {event['test_id'] or event['detail']}")
                    for file in stage.evidence.get("files", ()):
                        for diagnostic in file["diagnostics"]:
                            line = diagnostic["span"]["start"]["line"]
                            print(f"  {file['path']}:{line}: {diagnostic['code']} {diagnostic['message']}")
                        for assessment in file.get("assessments", ()):
                            print(f"  {file['path']}: {assessment['code']} {assessment['observation']['statement']}")
            return report.exit_code
        if args.command == "rules":
            print(json.dumps(rule_inventory(
                profile=args.profile, config=args.config, path=args.path, requested=args.rule,
            )))
            return 0
        options = {
            "config": args.config,
            "source_roots": args.source_root,
            "exclude": args.exclude,
            "feature_version": target_minor(args.target_version)
            if args.target_version is not None
            else None,
        }
        if args.command in ("lint", "fix"):
            builtins = {rule.code: rule for rule in RULE_CATALOG}
            rules = (
                [
                    builtins[name] if name in builtins else load_rule(name)
                    for name in args.rule
                ]
                if args.rule
                else None
            )
            if args.command == "fix":
                plans = preview_fixes(
                    args.paths or None, rules=rules, allow_unsafe=args.unsafe, **options
                )
                for plan in plans:
                    if args.apply:
                        plan.apply()
                    sys.stdout.buffer.write(plan.diff.encode("utf-8"))
                return 0
            stdin = "-" in args.paths
            if stdin and args.paths != ["-"]:
                raise ValueError("Lint stdin must be the only input path")
            if args.stdin_filename is not None and not stdin:
                raise ValueError("--stdin-filename requires - as the input path")
            result = lint(
                None if stdin else args.paths or None, rules=rules, profile=args.profile,
                isolated=args.isolated, stdin_source=sys.stdin.buffer.read() if stdin else None,
                stdin_filename=args.stdin_filename, **options,
            )
        elif args.command == "arch":
            result = check_architecture(args.paths or None, **options)
        elif args.command == "advise":
            result = advise(args.paths or None, preview=args.preview, **options)
        else:
            result = check(args.paths or None, **options)
    except (OSError, AdvisoryError, RuleError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 2
    if args.json or args.json_schema:
        payload = result.to_dict(
            schema=args.json_schema or (2 if args.command in ("lint", "arch") else 1)
        )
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
                    + (
                        f" [{diagnostic.severity}]"
                        if args.command == "arch" or diagnostic.severity != "error"
                        else ""
                    )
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
        if isinstance(result, AdviceReport):
            _print_assessments(result)
            for preview in result.previews or ():
                start = preview.span.start
                print(
                    f"{preview.path}:{start.line}:{start.byte_column + 1}: "
                    f"{preview.code} {preview.alternative} [conditional preview]"
                )
                if preview.problem is not None:
                    print(f"  Rejected  {preview.problem}")
                elif preview.diff:
                    print(preview.diff, end="")
        if args.command == "check" and result.passed:
            print(f"Checked {len(result.files)} Python file(s).")
    return 0 if result.passed else 1


def _print_assessments(report: AdviceReport) -> None:
    for file in report.files:
        for assessment in file.assessments:
            observation = assessment.observation
            position = observation.span.start
            print(
                f"{file.path}:{position.line}:{position.byte_column + 1}: "
                f"{assessment.code} {observation.statement} [advice]"
            )
            for evidence in assessment.evidence:
                print(f"  Evidence ({evidence.certainty})  {evidence.statement}")
            for claim in (*assessment.inferences, *assessment.consequences):
                print(f"  {claim.certainty.capitalize()}  {claim.statement}")
            assumptions = {item.id: item.statement for item in assessment.assumptions}
            for alternative in assessment.alternatives:
                print(f"  Alternative  {alternative.description}")
                for label, claims in (
                    ("Advantage", alternative.advantages),
                    ("Disadvantage", alternative.disadvantages),
                    ("Risk", alternative.risks),
                ):
                    for claim in claims:
                        print(f"    {label} ({claim.certainty})  {claim.statement}")
                for condition in alternative.preconditions:
                    print(f"    Condition  {assumptions[condition]}")
            recommendation = assessment.recommendation
            if recommendation is not None:
                print(f"  Recommendation  {recommendation.statement}")
                alternative = next(
                    item
                    for item in assessment.alternatives
                    if item.id == recommendation.alternative
                )
                for condition in recommendation.when:
                    if condition not in alternative.preconditions:
                        print(f"    When  {assumptions[condition]}")
