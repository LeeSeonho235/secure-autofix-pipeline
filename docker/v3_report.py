"""Gate the Linux verification artifact. Never copy raw validator reports into it."""

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "benchmarks/repair/kvalue_v3"
MODES = ("C0", "C2", "C2v", "C6")


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def check(ok: bool) -> None:
    if not ok:
        raise ValueError("Incomplete or inconsistent kvalue_v3 Docker verification")


def summarize(oracle: dict, hidden: dict, image_id: str, commit: str) -> dict:
    check(bool(re.fullmatch(r"sha256:[0-9a-f]{64}", image_id)))
    check(bool(re.fullmatch(r"[0-9a-f]{40}", commit)))
    base = (ROOT / "docker/v3.Dockerfile").read_text(encoding="utf-8").splitlines()[0]
    check(bool(re.fullmatch(r"FROM python:[\w.-]+@sha256:[0-9a-f]{64}", base)))
    check(oracle["runner"] == hidden["runner"] == "docker")
    check(oracle["kind"] == "oracle" and oracle["errors"] == [])
    check(hidden["kind"] == "verification" and hidden["errors"] == [])
    records = read(DATA / "sources.json")["candidates"]
    ids = {r["bug_id"] for r in records if r["decision"] == "selected"}
    frozen = read(DATA.parent / "kvalue_v3_hidden/freeze.json")
    check(len(ids) == 7 and ids == oracle["bugs"].keys() == hidden["bugs"].keys() == frozen.keys())

    check(hidden["controls"].keys() == ids)
    hidden_total = public_total = control_failures = 0
    counts = dict.fromkeys(MODES, 0)
    for record in records:
        if record["decision"] != "selected":
            continue
        bid = record["bug_id"]
        expected = {f"tests.test_cases::test_case_{i}": "failed" if case["regression"] else "passed"
                    for i, case in enumerate(record["cases"], 1)}
        labels = {v for case in record["cases"] for v in case["labels"]}
        row = oracle["bugs"][bid]
        check(set(row) == {"masking", *MODES} and row["masking"]["fn"] == 0)
        for mode in MODES:
            run = row[mode]
            check(run["status"] == "fixed" and run["verification"] == "structured")
            check(run["before"] == expected and run["after"] == dict.fromkeys(expected, "passed"))
            check(run["leftover"] == run["unknown"] == 0)
            check(run["raw_values"] == (len(labels) if mode == "C0" else 0))
            check(run["variables"] is (mode == "C2v") and run["shape"] is (mode == "C6"))
            counts[mode] += 1
        result = hidden["bugs"][bid]
        check(result["total"] == result["passed"] == frozen[bid]["total"] > 0)
        check(result["failed"] == 0)
        hidden_total += frozen[bid]["total"]
        diagnostic = hidden["controls"][bid]
        check(diagnostic["public_passed"] == len(expected) and diagnostic["repair_attempts"] == 1)
        check(diagnostic["public_pass_hidden_fail"] is True and type(diagnostic["hidden_failed"]) is int)
        check(0 < diagnostic["hidden_failed"] <= result["total"]
              and diagnostic["hidden_failed"] + diagnostic["hidden_passed"] == result["total"])
        public_total += len(expected)
        control_failures += diagnostic["hidden_failed"]
    check(sum(counts.values()) == 28)
    check(public_total == 23 and hidden_total == 35)
    control = hidden["negative_control"]
    failures = control["hidden_failed"]
    check(control == hidden["controls"]["pydantic_name_email_quote"])
    return {
        "kind": "verification", "runner": "docker", "commit": commit,
        "image_id": image_id, "base_image": base.removeprefix("FROM "),
        "oracle_structured_fixed": counts, "hidden_passed": hidden_total,
        "controls_detected": len(ids), "control_hidden_failures": control_failures,
        "negative_control": {"public_passed": 2, "hidden_failed": failures},
    }


if __name__ == "__main__":
    folder = ROOT / "eval_out/v3"
    summary = summarize(read(folder / "oracle.json"), read(folder / "hidden.json"),
                        sys.argv[1], os.environ["GITHUB_SHA"])
    (folder / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
