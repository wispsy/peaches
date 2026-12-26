"""Collect line coverage in the isolated script worker."""

import hashlib
import json
import runpy
import sys
from pathlib import Path

from .coverage import LineCollector


def main():
    request_path, receipt_path = map(Path, sys.argv[1:])
    request = json.loads(request_path.read_text(encoding="utf-8"))
    script = Path(request["script"])
    if hashlib.sha256(script.read_bytes()).hexdigest() != request["script_sha256"]:
        raise ValueError(f"Coverage script changed before measurement: {script}")
    script = str(script)
    sys.argv = [script, *request["arguments"]]
    with LineCollector(**request["settings"]) as collector:
        try:
            runpy.run_path(script, run_name="__main__")
        except SystemExit as error:
            if error.code not in (None, 0):
                raise
    receipt_path.write_text(json.dumps(collector.report().to_dict()), encoding="utf-8")


if __name__ == "__main__":
    main()
