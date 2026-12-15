"""Preregistered v3 comparisons. One pair per bug, irrespective of run count.

Available rates average each observed bug's non-infrastructure runs. Planned
rates count missing or unavailable outcomes as failures. Hidden pass rates
are therefore conditional on evaluation in the former and joint public and
hidden success in the latter. The separate run_rates describe recorded
executions and graded patches. They do not supply independent observations
for the sign tests.
"""

from __future__ import annotations

import json
from collections import Counter
from math import comb
from pathlib import Path
from statistics import fmean

_SOURCES = Path(__file__).resolve().parents[2] / "benchmarks/repair/kvalue_v3/sources.json"
_CONDITIONS = ("C0", "C2", "C2v", "C6")
_REPETITIONS = (1, 2, 3)
_FIRST = "first_attempt_success"
_FINAL = "final_success"
_METRICS = (_FIRST, _FINAL, "hidden_test_success", "public_pass_hidden_fail")


def exact_sign_test(improved: int, worsened: int) -> float:
    """Two-sided exact binomial tail under equal signs. Omit ties."""
    if min(improved, worsened) < 0:
        raise ValueError("Negative count")
    n = improved + worsened
    tail = sum(comb(n, i) for i in range(min(improved, worsened) + 1))
    return min(1.0, 2 * tail / 2**n)


def holm_adjust(p_values: list[float]) -> list[float]:
    """Step-down Holm adjustment in the input order."""
    adjusted = [0.0] * len(p_values)
    previous = 0.0
    for rank, i in enumerate(sorted(range(len(p_values)), key=p_values.__getitem__)):
        if not 0 <= p_values[i] <= 1:
            raise ValueError("Invalid probability")
        previous = min(1.0, max(previous, (len(p_values) - rank) * p_values[i]))
        adjusted[i] = previous
    return adjusted


def _index(rows: list[dict], ids: list[str]) -> dict:
    if not rows:
        raise ValueError("No observations")
    fields = ("experiment_id", "model", "kind")
    identity = tuple(rows[0].get(k) for k in fields)
    experiment, model, kind = identity
    if not experiment or not model or kind not in ("synthetic", "model"):
        raise ValueError("Expected one synthetic or model experiment")
    providers = set()
    index = {}
    for row in rows:
        if tuple(row.get(k) for k in fields) != identity or row["synthetic"] is not (
            kind == "synthetic"
        ):
            raise ValueError("Mixed experiment, provider, model or data kind")
        bid, condition, rep = row["bug_id"], row["condition"], row["repetition"]
        key = (bid, condition, rep)
        if (
            bid not in ids
            or condition not in _CONDITIONS
            or type(rep) is not int
            or rep not in _REPETITIONS
        ):
            raise ValueError("Unplanned observation")
        if key in index:
            raise ValueError("Duplicate observation")
        if row["status"] not in ("fixed", "failed", "blocked", "infra_error"):
            raise ValueError("Invalid run status")
        # Old rows could record a successful retry after a transport error.
        # Exclude the entire slot from available outcomes regardless of its last response.
        if any(req["outcome"] == "call_error" for req in row.get("requests", [])):
            row = dict(row, status="infra_error")
        if row.get("provider") is not None or row["status"] not in ("infra_error", "blocked"):
            providers.add(row.get("provider"))
        if len(providers) > 1:
            raise ValueError("Mixed providers")
        if row["status"] != "infra_error":
            if not all(
                isinstance(row[k], bool) for k in (_FIRST, _FINAL, "public_pass_hidden_fail")
            ):
                raise ValueError("Expected Boolean outcomes")
            if row["hidden_test_success"] is not None and not isinstance(
                row["hidden_test_success"], bool
            ):
                raise ValueError("Invalid hidden outcome")
            if (row[_FIRST] and not row[_FINAL]) or (row[_FINAL] and row["status"] != "fixed"):
                raise ValueError("Inconsistent public outcome")
            hidden = row["hidden_test_success"]
            if (
                (hidden is not None and not row[_FINAL])
                or row["public_pass_hidden_fail"] != (row[_FINAL] and hidden is False)
                or (
                    "hidden_test_result" in row
                    and {"passed": True, "failed": False}.get(row["hidden_test_result"]) != hidden
                )
            ):
                raise ValueError("Inconsistent hidden outcome")
        index[key] = row
    return index


def _fraction(numerator: int, denominator: int) -> dict:
    return {
        "numerator": numerator,
        "denominator": denominator,
        "rate": numerator / denominator if denominator else None,
    }


def _condition(index: dict, ids: list[str], condition: str) -> tuple[dict, dict]:
    by_bug = {bid: [] for bid in ids}
    planned = len(ids) * len(_REPETITIONS)
    missing = errors = 0
    outcomes = Counter()
    for bid in ids:
        for rep in _REPETITIONS:
            row = index.get((bid, condition, rep))
            if row is None:
                missing += 1
                continue
            outcomes.update(req["outcome"] for req in row.get("requests", []))
            if row["status"] == "infra_error":
                errors += 1
            else:
                by_bug[bid].append(row)
    means, rates = {}, {}
    for metric in _METRICS:
        values = {
            bid: [r[metric] for r in block if r[metric] is not None]
            for bid, block in by_bug.items()
        }
        means[metric] = {bid: fmean(v) for bid, v in values.items() if v}
        rates[metric] = {
            "positive_runs": sum(sum(v) for v in values.values()),
            "observed_runs": sum(map(len, values.values())),
            "observed_bugs": len(means[metric]),
            "available": fmean(means[metric].values()) if means[metric] else None,
            "planned": sum(sum(v) for v in values.values()) / planned,
        }
    # Include all recorded slots (including infrastructure errors) in the
    # overall denominator. Only definitive hidden grades enter the conditional one.
    recorded = planned - missing
    public = rates[_FINAL]["positive_runs"]
    graded = rates["hidden_test_success"]["observed_runs"]
    joint = rates["hidden_test_success"]["positive_runs"]
    failed = rates["public_pass_hidden_fail"]["positive_runs"]
    return {
        "planned_runs": planned,
        "recorded_runs": recorded,
        "available_runs": recorded - errors,
        "missing_runs": missing,
        "infra_errors": errors,
        "api_requests": sum(outcomes[k] for k in ("returned", "call_error", "length", "content_filter")),
        "valid_responses": outcomes["returned"],
        "output_limits": outcomes["length"],
        "policy_blocks": outcomes["content_filter"],
        "call_errors": outcomes["call_error"],
        "gateway_blocks": outcomes["gateway_block"],
        "hidden_infra_errors": sum(
            r.get("hidden_test_result") == "infra_error" for block in by_bug.values() for r in block
        ),
        "ungraded_public_passes": public - graded,
        "rates": rates,
        "run_rates": {
            "public_success": _fraction(public, recorded),
            "public_hidden_success": _fraction(joint, recorded),
            "public_pass_hidden_fail": _fraction(failed, recorded),
            "hidden_failure_given_public_pass": _fraction(failed, graded),
        },
    }, means


def _pair(means: dict, left: str, right: str, metric: str) -> dict:
    a, b = means[left][metric], means[right][metric]
    deltas = {bid: value - b[bid] for bid, value in a.items() if bid in b}
    up = sum(x > 0 for x in deltas.values())
    down = sum(x < 0 for x in deltas.values())
    return {
        "contrast": f"{left}-{right}",
        "metric": metric,
        "per_bug_delta": deltas,
        "improved": up,
        "worsened": down,
        "ties": len(deltas) - up - down,
        "mean_delta_pp": 100 * fmean(deltas.values()) if deltas else None,
        "sign_effect": (up - down) / (up + down) if up + down else None,
    }


def _group(index: dict, ids: list[str], primary: bool) -> dict:
    conditions, means = {}, {}
    for condition in _CONDITIONS:
        conditions[condition], means[condition] = _condition(index, ids, condition)
    public_complete = all(c["available_runs"] == c["planned_runs"] for c in conditions.values())
    complete = public_complete and not any(c["ungraded_public_passes"] for c in conditions.values())
    comparisons = {
        "rq1": _pair(means, "C2", "C0", _FIRST),
        "rq2": _pair(means, "C6", "C2", _FIRST),
        "recovery_gap": _pair(means, "C6", "C0", _FINAL),
        "rq3_first": _pair(means, "C2v", "C6", _FIRST),
        "rq3_final": _pair(means, "C2v", "C6", _FINAL),
    }
    rq1, rq2 = comparisons["rq1"], comparisons["rq2"]
    pair = (rq1, rq2)
    for result in pair:
        result["p_exact"] = result["p_holm"] = None
    if complete:
        p = [exact_sign_test(r["improved"], r["worsened"]) for r in pair]
        for result, raw, adjusted in zip(pair, p, holm_adjust(p), strict=True):
            result.update(p_exact=raw, p_holm=adjusted)
    # Subsets are sensitivity analyses. Non-significance never establishes equality.
    decision = None
    if primary and complete:
        decrease = rq1["p_holm"] < 0.05 and rq1["mean_delta_pp"] < 0
        increase = rq2["p_holm"] < 0.05 and rq2["mean_delta_pp"] > 0
        decision = {
            "rq1_decrease": decrease,
            "rq2_increase": increase,
            "recovery_signal": decrease
            and increase
            and comparisons["recovery_gap"]["mean_delta_pp"] >= -10,
            "rq3_within_10pp": all(
                abs(comparisons[k]["mean_delta_pp"]) <= 10 for k in ("rq3_first", "rq3_final")
            ),
        }
    return {
        "bug_ids": ids,
        "public_complete": public_complete,
        "complete": complete,
        "conditions": conditions,
        "comparisons": comparisons,
        "decision": decision,
    }


def analyze(rows: list[dict]) -> dict:
    """Analyze one run table. Preserve data kind and return only aggregate metrics."""
    records = json.loads(_SOURCES.read_text(encoding="utf-8"))["candidates"]
    selected = [r for r in records if r["decision"] == "selected"]
    groups = {
        "all": [r["bug_id"] for r in selected],
        "new_types": [r["bug_id"] for r in selected if not r["overlap_families"]],
        "without_team_only": [r["bug_id"] for r in selected if r["test_origin"] != "team"],
    }
    index = _index(rows, groups["all"])
    return {
        "kind": rows[0]["kind"],
        "synthetic": rows[0]["synthetic"],
        "groups": {name: _group(index, ids, name == "all") for name, ids in groups.items()},
    }
