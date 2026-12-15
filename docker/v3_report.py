"""Gate the Linux verification artifact. Never copy raw validator reports into it."""

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "benchmarks/repair/kvalue_v3"
WINDOWS = ROOT / "docs/prereg/results"
MODES = ("C0", "C2", "C2v", "C6")


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def check(ok: bool) -> None:
    if not ok:
        raise ValueError("Incomplete or inconsistent kvalue_v3 Docker verification")


def check_origin(value, runner: str) -> None:
    """Reject mixed provenance even if a nested row carries the flag."""
    if isinstance(value, dict):
        check(value.get("synthetic", False) is False and value.get("runner", runner) == runner)
        for item in value.values():
            check_origin(item, runner)
    elif isinstance(value, list):
        for item in value:
            check_origin(item, runner)


def check_counts(row: dict, *fields: str) -> None:
    check(all(type(row.get(k)) is int and row[k] >= 0 for k in fields))


def aggregate(oracle: dict, hidden: dict, runner: str) -> dict:
    check(oracle["runner"] == hidden["runner"] == runner)
    check_origin(oracle, runner)
    check_origin(hidden, runner)
    check(oracle["kind"] == "oracle" and oracle["errors"] == [])
    check(hidden["kind"] == "verification" and hidden["errors"] == [])
    records = read(DATA / "sources.json")["candidates"]
    ids = {r["bug_id"] for r in records if r["decision"] == "selected"}
    frozen = read(DATA.parent / "kvalue_v3_hidden/freeze.json")
    check(len(ids) == 7 and ids == oracle["bugs"].keys() == hidden["bugs"].keys() == frozen.keys())

    check(hidden["controls"].keys() == ids)
    hidden_total = public_total = 0
    failures_by_bug = {}
    diagnostics = {metric: dict.fromkeys(MODES, 0)
                   for metric in ("bracket_tokens", "derived_probe_hits", "in_chars")}
    counts = dict.fromkeys(MODES, 0)
    for record in records:
        if record["decision"] != "selected":
            continue
        bid = record["bug_id"]
        expected = {f"tests.test_cases::test_case_{i}": "failed" if case["regression"] else "passed"
                    for i, case in enumerate(record["cases"], 1)}
        labels = {v for case in record["cases"] for v in case["labels"]}
        row = oracle["bugs"][bid]
        check(set(row) == {"masking", *MODES})
        check_counts(row["masking"], "triggers", "tp", "fn", "fp")
        check(row["masking"]["round_trip"] is True and row["masking"]["fn"] == 0)
        check(row["masking"]["triggers"] == sum(c["regression"] for c in record["cases"]))
        check(row["masking"]["tp"] == record["masking_counts"]["tp"])
        for mode in MODES:
            run = row[mode]
            check_counts(run, "leftover", "unknown", "raw_values", *diagnostics)
            check(run["in_chars"] > 0)
            if mode in ("C2", "C6"):
                check(run["bracket_tokens"] > 0)
            check(run["status"] == "fixed" and run["verification"] == "structured")
            check(run["before"] == expected and run["after"] == dict.fromkeys(expected, "passed"))
            check(run["leftover"] == run["unknown"] == 0)
            check(run["raw_values"] == (len(labels) if mode == "C0" else 0))
            check(run["variables"] is (mode == "C2v") and run["shape"] is (mode == "C6"))
            for metric, totals in diagnostics.items():
                totals[mode] += run[metric]
            counts[mode] += 1
        result = hidden["bugs"][bid]
        check_counts(result, "total", "passed", "failed")
        check(result["total"] == result["passed"] == frozen[bid]["total"] > 0)
        check(result["failed"] == 0)
        hidden_total += result["passed"]
        diagnostic = hidden["controls"][bid]
        check_counts(diagnostic, "public_passed", "repair_attempts", "hidden_failed", "hidden_passed")
        check(diagnostic["public_passed"] == len(expected) and diagnostic["repair_attempts"] == 1)
        check(diagnostic["public_pass_hidden_fail"] is True)
        check(0 < diagnostic["hidden_failed"] <= result["total"]
              and diagnostic["hidden_failed"] + diagnostic["hidden_passed"] == result["total"])
        public_total += diagnostic["public_passed"]
        failures_by_bug[bid] = diagnostic["hidden_failed"]
    check(sum(counts.values()) == 28)
    check(public_total == 23 and hidden_total == 35)
    control = hidden["negative_control"]
    check(control == hidden["controls"]["pydantic_name_email_quote"])
    return {
        "oracle_structured_fixed": counts, "oracle_total": sum(counts.values()),
        "hidden_passed": hidden_total, "control_public_passed": public_total,
        "controls_detected": len(failures_by_bug),
        "control_hidden_failures": sum(failures_by_bug.values()),
        "control_hidden_failures_by_bug": failures_by_bug,
        "negative_control": {"public_passed": control["public_passed"],
                             "hidden_failed": control["hidden_failed"]},
        "diagnostics": diagnostics,
    }


def summarize(oracle: dict, hidden: dict, image_id: str, commit: str) -> dict:
    check(bool(re.fullmatch(r"sha256:[0-9a-f]{64}", image_id)))
    check(bool(re.fullmatch(r"[0-9a-f]{40}", commit)))
    base = (ROOT / "docker/v3.Dockerfile").read_text(encoding="utf-8").splitlines()[0]
    check(bool(re.fullmatch(r"FROM python:[\w.-]+@sha256:[0-9a-f]{64}", base)))
    linux = aggregate(oracle, hidden, "docker")
    # Keep the Windows reference separate. Never fill absent Linux counts from it.
    windows = aggregate(read(WINDOWS / "2026-12-15-kvalue-v3/oracle.json"),
                        read(WINDOWS / "2026-12-15-kvalue-v3-hidden/hidden.json"), "process")
    differences = {key: {"windows": windows[key], "linux": value}
                   for key, value in linux.items() if value != windows[key]}
    return {
        "kind": "verification", "runner": "docker", "synthetic": False, "commit": commit,
        "image_id": image_id, "base_image": base.removeprefix("FROM "),
        "base_image_digest": base.split("@")[1], **linux,
        "windows_comparison": {
            "grading_match": not (differences.keys() - {"diagnostics"}),
            "differences": differences,
        },
    }


if __name__ == "__main__":
    folder = ROOT / "eval_out/v3"
    summary = summarize(read(folder / "oracle.json"), read(folder / "hidden.json"),
                        sys.argv[1], os.environ["GITHUB_SHA"])
    (folder / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
