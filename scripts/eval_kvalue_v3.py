"""Offline-only v3 tools. No provider, live model, credentials or connectivity check."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from kvalue_v3.controls import verify
from kvalue_v3.plan import inspect_progress, plan, resume, validate_plan
from kvalue_v3.records import Row, checked, resources
from kvalue_v3.runner import preview
from kvalue_v3.stats import analyze
from pydantic import TypeAdapter
from validate_kvalue_v3 import MODES, ReviewedProcess

from secure_autofix.sandbox import DockerSandbox


def analyze_table(rows):
    clean = [checked(r) for r in rows]
    result = analyze(clean)
    for group in result["groups"].values():
        group["resources"] = {
            c: resources([r for r in clean if r["condition"] == c and r["bug_id"] in group["bug_ids"]])
            for c in MODES
        }
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode in ("plan", "dry-run", "progress", "verify", "schema", "analyze"):
        sub = modes.add_parser(mode)
        sub.add_argument("--out", type=Path, required=True)
        if mode in ("dry-run", "progress"):
            sub.add_argument("--state", type=Path, required=True)
        if mode == "verify":
            sub.add_argument("--runner", choices=("docker", "process"), default="docker",
                             help="process requires an already isolated, network-disabled host")
        if mode == "analyze":
            sub.add_argument("--input", type=Path, required=True, help="JSON array of v3 rows")
    args = parser.parse_args(argv)
    jobs = plan()
    validate_plan(jobs)
    ok = True
    if args.mode == "verify":
        if args.runner == "docker":
            if not sys.platform.startswith("linux") or not DockerSandbox.available():
                raise RuntimeError("Linux Docker unavailable")
            runner = DockerSandbox(timeout_s=120)
        else:
            runner = ReviewedProcess()
        data = verify(runner, args.runner)
        ok = not data["errors"]
    elif args.mode == "plan":
        data = {"kind": "plan", "jobs": jobs}
    elif args.mode in ("dry-run", "progress"):
        if args.state.resolve() == args.out.resolve():
            raise ValueError("State and output must differ")
        if args.mode == "dry-run":
            summary = resume(args.state, jobs, preview, checked, experiment_id="v3-dry-v1")
            ok = summary["completed"] == len(jobs) and all(
                r["status"] == "dry_run" for r in summary["rows"])
        else:
            summary = inspect_progress(args.state, jobs, checked, experiment_id="v3-dry-v1")
        data = {"kind": "dry_run", "synthetic": True, **summary}
    elif args.mode == "schema":
        data = {"$schema": "https://json-schema.org/draft/2020-12/schema",
                **TypeAdapter(list[Row]).json_schema()}
    else:
        data = analyze_table(json.loads(args.input.read_text(encoding="utf-8")))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = args.out.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, allow_nan=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    tmp.replace(args.out)
    print(args.mode, "ok" if ok else "incomplete")
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        # Provider, sandbox and validation exceptions may contain payload fragments.
        sys.exit("v3 operation failed. Check inputs and checkpoint status.")
