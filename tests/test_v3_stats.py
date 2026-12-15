"""Synthetic outcomes only. No model, sandbox, archived results or fixture execution."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from kvalue_v3.stats import analyze, exact_sign_test, holm_adjust  # noqa: E402

BUGS = [
    b["path"]
    for b in json.loads(
        (ROOT / "benchmarks/repair/kvalue_v3/manifest.json").read_text(encoding="utf-8")
    )["bugs"]
]


def synthetic(bid, condition, rep, *, first=True, final=True, hidden=True):
    return {
        "experiment_id": "synthetic-stats",
        "model": "fixture",
        "kind": "synthetic",
        "synthetic": True,
        "bug_id": bid,
        "condition": condition,
        "repetition": rep,
        "status": "fixed" if final else "failed",
        "first_attempt_success": first,
        "final_success": final,
        "hidden_test_success": hidden if final else None,
        "public_pass_hidden_fail": final and not hidden,
    }


def complete():
    return [
        synthetic(bid, cond, rep, first=cond != "C2")
        for bid in BUGS
        for cond in ("C0", "C2", "C2v", "C6")
        for rep in range(1, 4)
    ]


def test_exact_two_sided_excludes_ties_and_handles_all_ties():
    assert exact_sign_test(0, 0) == exact_sign_test(3, 3) == 1
    assert exact_sign_test(1, 6) == exact_sign_test(6, 1) == 16 / 128
    assert exact_sign_test(7, 0) == 2 / 128
    with pytest.raises(ValueError):
        exact_sign_test(-1, 0)


def test_holm_monotone_original_order_and_cap():
    assert holm_adjust([0.04, 0.01, 0.011]) == pytest.approx([0.04, 0.03, 0.03])
    assert holm_adjust([0.6, 0.8]) == [1, 1]
    assert holm_adjust([0.02, 0.02]) == [0.04, 0.04]
    with pytest.raises(ValueError):
        holm_adjust([float("nan")])


def test_one_sign_per_bug_groups_and_primary_rule():
    report = analyze(complete())
    assert report["kind"] == "synthetic" and report["synthetic"] is True
    json.dumps(report, allow_nan=False)
    groups = report["groups"]
    assert [len(groups[k]["bug_ids"]) for k in ("all", "new_types", "without_team_only")] == [
        7,
        4,
        6,
    ]
    assert "email_role_typo" not in groups["without_team_only"]["bug_ids"]
    assert groups["new_types"]["decision"] is None
    assert groups["new_types"]["comparisons"]["rq1"]["p_exact"] == 2 / 16
    all_bugs = groups["all"]
    assert all_bugs["complete"] and all(all_bugs["decision"].values())
    a, b = (all_bugs["comparisons"][q] for q in ("rq1", "rq2"))
    assert a["worsened"] == b["improved"] == 7
    assert a["mean_delta_pp"] == -100 and b["sign_effect"] == 1
    assert a["p_exact"] == 2 / 128 and b["p_holm"] == 4 / 128
    assert all_bugs["comparisons"]["rq3_first"]["sign_effect"] is None


def test_non_significant_after_holm_and_wrong_direction():
    rows = complete()
    for r in rows:
        if r["bug_id"] == BUGS[0]:
            r["first_attempt_success"] = True
    group = analyze(rows)["groups"]["all"]
    rq1 = group["comparisons"]["rq1"]
    assert rq1["ties"] == 1 and rq1["p_exact"] < 0.05 < rq1["p_holm"]
    assert not group["decision"]["recovery_signal"]
    reverse = [dict(r, first_attempt_success=not r["first_attempt_success"]) for r in complete()]
    decision = analyze(reverse)["groups"]["all"]["decision"]
    assert not decision["rq1_decrease"] and not decision["rq2_increase"]


@pytest.mark.parametrize("loss,expected", [(2, True), (3, False)])
def test_ten_percentage_point_rules_are_separate_from_signs(loss, expected):
    rows = complete()
    for r in rows:
        if r["condition"] == "C6" and r["bug_id"] == BUGS[0] and r["repetition"] <= loss:
            r.update(synthetic(BUGS[0], "C6", r["repetition"], first=False, final=False))
    group = analyze(rows)["groups"]["all"]
    assert group["comparisons"]["recovery_gap"]["mean_delta_pp"] == pytest.approx(-100 * loss / 21)
    assert group["decision"]["rq2_increase"]
    assert group["decision"]["recovery_signal"] is expected
    assert group["decision"]["rq3_within_10pp"] is expected


def test_missing_and_errors_use_distinct_denominators_without_confirmation():
    rows = [
        synthetic(BUGS[0], "C0", 1),
        dict(synthetic(BUGS[0], "C0", 2), status="infra_error"),
        *(synthetic(BUGS[1], "C0", i, first=False) for i in range(1, 4)),
        synthetic(BUGS[1], "C2", 3),
    ]
    group = analyze(rows)["groups"]["all"]
    assert not group["complete"] and group["decision"] is None
    base = group["conditions"]["C0"]
    assert (base["available_runs"], base["missing_runs"], base["infra_errors"]) == (4, 16, 1)
    rates = base["rates"]["first_attempt_success"]
    assert rates["available"] == 0.5  # equal bug weights rather than 1/4 by row
    assert rates["planned"] == 1 / 21
    assert group["conditions"]["C6"]["rates"]["final_success"]["available"] is None
    assert group["comparisons"]["rq1"]["per_bug_delta"] == {BUGS[1]: 1}
    assert group["comparisons"]["rq1"]["p_exact"] is None


def test_hidden_is_distinct_from_public_success():
    rows = [
        synthetic(BUGS[0], "C0", 1),
        synthetic(BUGS[0], "C0", 2, hidden=False),
        synthetic(BUGS[0], "C0", 3, first=False, final=False),
    ]
    condition = analyze(rows)["groups"]["all"]["conditions"]["C0"]
    rates = condition["rates"]
    assert rates["final_success"]["available"] == 2 / 3
    assert rates["hidden_test_success"]["available"] == 1 / 2
    assert rates["hidden_test_success"]["observed_runs"] == 2
    assert rates["public_pass_hidden_fail"]["available"] == 1 / 3
    assert rates["public_pass_hidden_fail"]["positive_runs"] == 1
    assert condition["run_rates"] == {
        "public_success": {"numerator": 2, "denominator": 3, "rate": 2 / 3},
        "public_hidden_success": {"numerator": 1, "denominator": 3, "rate": 1 / 3},
        "public_pass_hidden_fail": {"numerator": 1, "denominator": 3, "rate": 1 / 3},
        "hidden_failure_given_public_pass": {"numerator": 1, "denominator": 2, "rate": 1 / 2},
    }


@pytest.mark.parametrize("final_status", ["fixed", "failed", "infra_error"])
def test_transport_error_makes_the_same_slot_incomplete_for_any_later_result(final_status):
    rows = complete()
    rows[0].update(
        status=final_status,
        first_attempt_success=False,
        final_success=final_status == "fixed",
        hidden_test_success=True if final_status == "fixed" else None,
        requests=[{"outcome": "call_error"}, {"outcome": "returned"}],
    )
    group = analyze(rows)["groups"]["all"]
    assert rows[0]["status"] == final_status  # preserve the input evidence
    assert not group["complete"] and not group["public_complete"] and group["decision"] is None
    assert group["comparisons"]["rq1"]["p_holm"] is None
    c = group["conditions"]["C0"]
    assert c["infra_errors"] == 1 and c["recorded_runs"] == 21 and c["available_runs"] == 20
    assert c["rates"]["final_success"]["available"] == 1
    assert c["rates"]["final_success"]["planned"] == 20 / 21
    assert c["run_rates"]["public_success"]["rate"] == 20 / 21
    assert c["run_rates"]["hidden_failure_given_public_pass"]["denominator"] == 20


def test_count_dispatch_and_responses_separately_including_errors_and_blocks():
    rows = [
        dict(synthetic(BUGS[0], "C2", 1, first=False),
             requests=[{"outcome": "returned"}, {"outcome": "returned"}]),
        dict(synthetic(BUGS[0], "C2", 2, first=False, final=False),
             status="infra_error", requests=[{"outcome": "call_error"}] * 3),
        dict(synthetic(BUGS[0], "C2", 3, first=False, final=False),
             status="blocked", requests=[{"outcome": "gateway_block"}]),
    ]
    c = analyze(rows)["groups"]["all"]["conditions"]["C2"]
    assert c["api_requests"] == 5 and c["valid_responses"] == 2
    assert c["call_errors"] == 3 and c["gateway_blocks"] == 1
    assert c["rates"]["first_attempt_success"]["positive_runs"] == 0
    assert c["rates"]["final_success"]["available"] == 1 / 2
    assert c["run_rates"]["public_success"]["rate"] == 1 / 3
    assert c["run_rates"]["hidden_failure_given_public_pass"]["denominator"] == 1


@pytest.mark.parametrize("result", ["not_run", "infra_error"])
def test_missing_hidden_verdict_preserves_public_score_without_counting_failure(result):
    rows = complete()
    rows[0].update(hidden_test_result=result, hidden_test_success=None)
    group = analyze(rows)["groups"]["all"]
    assert group["public_complete"] and not group["complete"] and group["decision"] is None
    c = group["conditions"]["C0"]
    assert c["ungraded_public_passes"] == 1 and c["hidden_infra_errors"] == int(result == "infra_error")
    assert c["run_rates"]["public_success"]["rate"] == 1
    assert c["run_rates"]["public_hidden_success"]["rate"] == 20 / 21
    assert c["run_rates"]["public_pass_hidden_fail"]["numerator"] == 0
    assert c["run_rates"]["hidden_failure_given_public_pass"] == {
        "numerator": 0, "denominator": 20, "rate": 0,
    }


def test_zero_graded_patches_do_not_imply_zero_hidden_failure_rate():
    rows = [
        dict(synthetic(BUGS[0], "C0", 1), hidden_test_result="infra_error", hidden_test_success=None),
        synthetic(BUGS[0], "C0", 2, first=False, final=False),
    ]
    conditions = analyze(rows)["groups"]["all"]["conditions"]
    assert conditions["C0"]["run_rates"]["hidden_failure_given_public_pass"] == {
        "numerator": 0, "denominator": 0, "rate": None,
    }
    assert all(x["rate"] is None for x in conditions["C2"]["run_rates"].values())


def test_conditional_rate_describes_patches_and_preserves_bug_means():
    rows = [
        synthetic(BUGS[0], "C0", 1, hidden=False),
        *(synthetic(BUGS[1], "C0", rep) for rep in range(1, 4)),
    ]
    c = analyze(rows)["groups"]["all"]["conditions"]["C0"]
    assert c["run_rates"]["hidden_failure_given_public_pass"]["rate"] == 1 / 4
    assert c["rates"]["hidden_test_success"]["available"] == 1 / 2


def test_reject_hidden_failed_when_no_hidden_verdict():
    row = dict(synthetic(BUGS[0], "C2", 1, hidden=False), hidden_test_result="infra_error")
    with pytest.raises(ValueError, match="Inconsistent hidden"):
        analyze([row])


def test_missing_provider_before_dispatch_does_not_hide_errors():
    rows = [
        dict(synthetic(BUGS[0], "C2", 1), provider="fixture"),
        dict(synthetic(BUGS[0], "C2", 2), status="infra_error",
             requests=[{"outcome": "call_error"}]),
        dict(synthetic(BUGS[0], "C2", 3), provider="fixture", hidden_test_result="infra_error",
             hidden_test_success=None),
    ]
    condition = analyze(rows)["groups"]["all"]["conditions"]["C2"]
    assert condition["infra_errors"] == condition["hidden_infra_errors"] == 1
    assert condition["call_errors"] == 1
    assert condition["rates"]["hidden_test_success"]["observed_runs"] == 1


@pytest.mark.parametrize(
    "change",
    [
        {"experiment_id": "other"},
        {"synthetic": False},
        {"model": "other"},
        {"provider": "other"},
        {"kind": "oracle"},
        {"kind": "dry_run"},
        {"repetition": 0},
        {"bug_id": "other"},
        {"condition": "C5"},
        {"first_attempt_success": 1},
        {"repetition": 1},
    ],
)
def test_reject_invalid_or_pooled_observations(change):
    rows = complete()[:2]
    rows[1].update(change)
    with pytest.raises(ValueError):
        analyze(rows)


def test_reject_non_experimental_inputs():
    for kind in ("oracle", "dry_run"):
        with pytest.raises(ValueError):
            analyze([dict(complete()[0], kind=kind, synthetic=False)])
