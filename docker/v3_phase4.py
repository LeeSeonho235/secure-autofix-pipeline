"""Check synthetic checkpoint transfer and Docker controls, then export aggregates only."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from kvalue_v3.openrouter import BASE, MAXIMUM, NUSD, RATES, config  # noqa: E402
from kvalue_v3.plan import _fingerprint, plan  # noqa: E402
from kvalue_v3.records import checked, resources  # noqa: E402
from kvalue_v3.stats import _fraction  # noqa: E402

# Independent expectations for the fixture sequence, including the Docker prefix.
CASES = (
    ("first", 1, "passed"),
    ("retry", 2, "passed"),
    ("hidden_fail", 1, "failed"),
    ("all_wrong", 3, "not_run"),
    ("hidden_error", 1, "infra_error"),
)
EXPERIMENT = "v3-synthetic-v1"
MOCK_CHARGE = 1_500_000  # nano-USD, deliberately distinct from the token estimate


def _check(ok, stage):
    if not ok:
        raise ValueError(f"Invalid synthetic verification at {stage}")


def _canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False)


def _rates(rows):
    count = len(rows)
    joint = sum(r["hidden_test_result"] == "passed" for r in rows)
    failures = sum(r["public_pass_hidden_fail"] for r in rows)
    return {
        "first_attempt_success": _fraction(sum(r["first_attempt_success"] for r in rows), count),
        "public_success": _fraction(sum(r["final_success"] for r in rows), count),
        "public_hidden_success": _fraction(joint, count),
        "public_pass_hidden_fail": _fraction(failures, count),
        "hidden_failure_given_public_pass": _fraction(failures, joint + failures),
    }


def _aggregate(data, identity, *, image, executed, reused, paused):
    size = executed + reused
    jobs = plan()[:size]
    rows = [checked(r) for r in data["rows"]]
    _check(len(rows) == size, "slot count")
    cases = Counter()
    requests = []
    for i, (row, job) in enumerate(zip(rows, jobs, strict=True)):
        case, attempts, hidden = CASES[i % len(CASES)]
        cases[case] += 1
        _check(row["experiment_id"] == EXPERIMENT and row["synthetic"] is True
               and all(row[k] == job[k] for k in ("bug_id", "condition", "repetition")),
               "synthetic slot identity and order")
        _check(row["status"] == ("failed" if hidden == "not_run" else "fixed")
               and row["verification_status"] == "structured"
               and row["hidden_test_result"] == hidden and row["execution_time"] is not None
               and row["repair_attempts"] == row["valid_responses"] == attempts
               and row["uncertain_requests"] == 0, "fixture verdict")
        estimate = (500 * attempts * RATES[0] + 200 * attempts * RATES[1]) / 1_000_000
        _check(row["cost"]["estimated_cost"] == estimate, "token estimate")
        for request in row["requests"]:
            _check(request["actual_cost"] == MOCK_CHARGE / NUSD and
                   request["token_usage"] == {"input_tokens": 500, "output_tokens": 200,
                                               "reasoning_tokens": 20}, "mock usage")
            requests.append({
                "session": job["session_id"], "attempt": request["attempt"],
                "maximum_nusd": MAXIMUM, "actual_nusd": MOCK_CHARGE,
                "state": "settled", "reason": None, "provider_ok": True,
            })
    _check(_canonical(data["requests"]) == _canonical(requests), "request journal")
    spent = len(requests) * MOCK_CHARGE
    counters = {
        "image": image, "executed": executed, "reused": reused, "completed": size,
        "missing": 84 - size, "infra_errors": 0, "lost_sessions": [],
        "acknowledged_sessions": [], "api_requests": len(requests), "uncertain_requests": 0,
        "spent_nusd": spent, "held_nusd": 0, "remaining_nusd": NUSD - spent,
        "paused": paused, "pause_reason": "manual" if paused else None,
    }
    expected = {**identity, **counters}
    _check(_canonical({k: data[k] for k in expected}) == _canonical(expected),
           "checkpoint metadata and totals")
    return {
        "synthetic": True, **counters, "cases": dict(cases),
        "hidden_infra_errors": cases["hidden_error"], "run_rates": _rates(rows),
        "resources": resources(rows),
    }


def summarize(resumed, replay, docker, *, commit, checkpoint, first_host, second_host, image):
    _check(re.fullmatch("[0-9a-f]{40}", commit) and re.fullmatch("sha256:[0-9a-f]{64}", image),
           "commit and image")
    _check(all(re.fullmatch("[0-9a-f]{64}", s) for s in (checkpoint, first_host, second_host))
           and first_host != second_host, "checkpoint and independent runners")
    dockerfile = (ROOT / "docker/v3.Dockerfile").read_text(encoding="utf-8")
    _check(dockerfile.splitlines()[0] == f"FROM {BASE}", "pinned Docker base")
    identity = {
        "synthetic": True, "experiment_id": EXPERIMENT, "commit": commit,
        "plan_hash": _fingerprint(plan(), EXPERIMENT), "config": config(),
        "config_hash": hashlib.sha256(_canonical(config()).encode()).hexdigest(),
        "budget_nusd": NUSD,
    }
    complete = _aggregate(resumed, identity, image="synthetic", executed=67, reused=17, paused=False)
    _check(_canonical(replay) == _canonical({**resumed, "executed": 0, "reused": 84}),
           "unchanged replay")
    controls = _aggregate(docker, identity, image=image, executed=3, reused=0, paused=True)
    prefix_requests = sum(row["api_requests"] for row in resumed["rows"][:17])
    return {
        "kind": "verification", **identity, "checkpoint_sha256": checkpoint,
        "first_host": first_host, "second_host": second_host, "different_hosts": True,
        "prefix_requests": prefix_requests,
        "resumed": {**complete, "new_requests": complete["api_requests"] - prefix_requests},
        "replay": {"executed": 0, "reused": 84, "new_requests": 0, "unchanged": True},
        "docker": controls,
    }


def main():
    folder = ROOT / "eval_out/v3"
    inputs = [json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
              for name in ("resumed", "replay", "docker")]
    result = summarize(*inputs, commit=os.environ["GITHUB_SHA"],
                       checkpoint=os.environ["CHECKPOINT_SHA256"],
                       first_host=os.environ["FIRST_HOST"], second_host=os.environ["SECOND_HOST"],
                       image=os.environ["IMAGE_ID"])
    (folder / "phase4.json").write_text(json.dumps(result, allow_nan=False, indent=2) + "\n",
                                        encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
