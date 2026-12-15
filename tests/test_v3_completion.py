"""Audit in-memory ledger fixtures. No repair, model, checkpoint or test suite execution."""

import hashlib
import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from kvalue_v3.completion import audit  # noqa: E402
from kvalue_v3.openrouter import MAXIMUM, NUSD, PROVIDER, config  # noqa: E402
from kvalue_v3.plan import plan  # noqa: E402

JOBS = plan()
TEMPLATE = json.loads((ROOT / "docs/kvalue_v3/synthetic.json").read_text(encoding="utf-8"))[0]
PROVIDER_HASH = "p-" + hashlib.sha256(PROVIDER.encode()).hexdigest()[:16]
COST = 0.0000010001
ROUNDED = 1001


def fixture(n=84, *, synthetic=False):
    """Represent a hypothetical model table only in memory to exercise the positive gate."""
    experiment = "v3-synthetic-v1" if synthetic else "v3-model-v1"
    rows, requests = [], []
    for job in JOBS[:n]:
        row = deepcopy(TEMPLATE)
        row.update({k: job[k] for k in ("bug_id", "condition", "repetition")})
        if not synthetic:
            row.update(experiment_id=experiment, kind="model", model=job["model"],
                       provider=PROVIDER_HASH, synthetic=False)
        row["requests"][0].update(actual_cost=COST, billing_uncertain=False, finish_reason="stop")
        row["cost"]["actual_cost"] = COST
        rows.append(row)
        requests.append(dict(session=job["session_id"], attempt=1, maximum_nusd=MAXIMUM,
                             actual_nusd=ROUNDED, state="settled", reason=None, provider_ok=True))
    return dict(config=config(), experiment_id=experiment, synthetic=synthetic,
                paused=False, pause_reason=None, rows=rows, requests=requests,
                completed=n, missing=84 - n, lost_sessions=[], infra_errors=0,
                api_requests=n, uncertain_requests=0, budget_nusd=NUSD, held_nusd=0,
                spent_nusd=ROUNDED * n, remaining_nusd=NUSD - ROUNDED * n)


def test_all_planned_and_graded_preserves_reported_cost_and_ledger_rounding():
    data = fixture()
    # A real hidden failure is an observation and does not invalidate completion.
    data["rows"][0].update(hidden_test_result="failed", hidden_test_success=False,
                           public_pass_hidden_fail=True)
    before = deepcopy(data)
    result = audit(data)
    assert result["complete"] and result["stats_complete"] and result["model_only"]
    assert result["reasons"] == [] and result["recorded"] == result["planned"] == 84
    assert result["reported_cost_usd"] == pytest.approx(COST * 84)
    assert result["spent_nusd"] == ROUNDED * 84
    assert result["remaining_nusd"] == NUSD - result["spent_nusd"]
    assert data == before


@pytest.mark.parametrize("n", [0, 1, 83])
def test_no_research_claim_for_an_empty_or_partial_table(n):
    result = audit(fixture(n))
    assert not result["complete"] and not result["stats_complete"]
    assert result["missing"] == 84 - n and result["recorded"] == n
    assert result["lost_sessions"] == []
    if not n:
        assert result["reported_cost_usd"] is None


def test_lost_result_retains_charge_and_cannot_complete_even_with_no_missing_slots():
    data = fixture()
    data["rows"].pop()
    data.update(lost_sessions=[JOBS[-1]["session_id"]], completed=83)
    result = audit(data)
    assert not result["complete"] and result["missing"] == 0
    assert result["lost_sessions"] == data["lost_sessions"]
    assert result["ledger_balanced"] and result["spent_nusd"] == ROUNDED * 84
    assert result["reported_cost_usd"] is None


def test_gateway_block_is_observed_but_has_no_charge_or_provider():
    data = fixture()
    row = data["rows"][-1]
    req = row["requests"][0]
    req.update(outcome="gateway_block", actual_cost=None, finish_reason=None,
               token_usage=dict.fromkeys(row["token_usage"]))
    req["exposure_metrics"]["gateway_blocks"] = 1
    row.update(status="blocked", public_test_result="failed", first_attempt_success=False,
               final_success=False, hidden_test_result="not_run", hidden_test_success=None,
               api_requests=0, valid_responses=0, provider=None, token_usage=req["token_usage"],
               exposure_metrics=req["exposure_metrics"])
    row["cost"].update(actual_cost=None, estimated_cost=None)
    data["requests"].pop()
    data.update(api_requests=83, spent_nusd=83 * ROUNDED, remaining_nusd=NUSD - 83 * ROUNDED)
    result = audit(data)
    assert result["complete"] and result["unpriced_requests"] == 0
    assert result["reported_cost_usd"] == pytest.approx(83 * COST)


@pytest.mark.parametrize("grade", ["infra_error", "not_run"])
def test_public_pass_requires_definite_hidden_grade(grade):
    data = fixture()
    data["rows"][6].update(hidden_test_result=grade, hidden_test_success=None)
    result = audit(data)
    assert not result["complete"] and not result["stats_complete"]
    assert result["ungraded_public_passes"] == 1
    assert result["hidden_infra_errors"] == int(grade == "infra_error")


def test_synthetic_dry_mixed_duplicate_and_wrong_provider_are_never_complete():
    synthetic = fixture(synthetic=True)
    result = audit(synthetic)
    assert result["stats_complete"] and not result["model_only"] and not result["complete"]
    for change in ({"kind": "dry_run"}, {"provider": "p-" + "f" * 16},
                   {"model": "another-model"}, synthetic["rows"][0], fixture(2)["rows"][1]):
        data = fixture()
        data["rows"][0].update(change)
        assert not audit(data)["complete"]
    data = fixture()
    for row in data["rows"]:
        row["provider"] = "p-" + "a" * 16
    result = audit(data)
    assert result["stats_complete"] and not result["complete"]


def test_uncertain_billing_even_after_review_holds_the_full_reservation():
    data = fixture()
    row = data["rows"][-1]
    row.update(status="infra_error", public_test_result="unverified", first_attempt_success=False,
               final_success=False, hidden_test_result="not_run", hidden_test_success=None,
               uncertain_requests=1)
    row["requests"][0].update(actual_cost=None, billing_uncertain=True)
    row["cost"]["actual_cost"] = None
    data["requests"][-1].update(actual_nusd=None, state="uncertain", reason="missing_cost")
    data.update(uncertain_requests=1, held_nusd=MAXIMUM, spent_nusd=83 * ROUNDED,
                remaining_nusd=NUSD - 83 * ROUNDED - MAXIMUM, infra_errors=1, completed=83)
    result = audit(data)
    assert not result["complete"] and result["ledger_balanced"]
    assert result["uncertain_requests"] == result["unpriced_requests"] == result["infra_errors"] == 1
    assert result["reported_cost_usd"] is None
    assert result["held_nusd"] == MAXIMUM and result["spent_nusd"] == 83 * ROUNDED


@pytest.mark.parametrize("field", [
    "budget_nusd", "spent_nusd", "held_nusd", "remaining_nusd", "api_requests", "uncertain_requests",
])
def test_financial_mismatch_blocks_otherwise_complete_plan(field):
    data = fixture()
    data[field] += 1
    result = audit(data)
    assert result["stats_complete"] and not result["complete"] and not result["ledger_balanced"]


def test_individual_charges_must_match_even_when_grand_total_is_correct():
    data = fixture()
    data["requests"][0]["actual_nusd"] += 1
    data["requests"][1]["actual_nusd"] -= 1
    assert "ledger_mismatch" in audit(data)["reasons"]


def test_legacy_or_conflicting_finish_evidence_cannot_certify_new_studies():
    data = fixture()
    data["rows"][0]["requests"][0].pop("finish_reason")
    result = audit(data)
    assert result["stats_complete"] and not result["complete"]
    assert "unverified_finish" in result["reasons"]
    data["rows"][0]["requests"][0]["finish_reason"] = "stop"
    data["requests"][0]["reason"] = "length"
    assert "unverified_finish" in audit(data)["reasons"]


def test_pause_or_hold_blocks_completion_even_if_rows_are_present():
    data = fixture()
    data.update(paused=True, pause_reason="manual")
    assert "paused" in audit(data)["reasons"]
    data.update(paused=False, pause_reason=None)
    data["requests"][-1]["state"] = "uncertain"
    data.update(uncertain_requests=1, held_nusd=MAXIMUM - ROUNDED,
                remaining_nusd=NUSD - 83 * ROUNDED - MAXIMUM)
    result = audit(data)
    assert result["stats_complete"] and not result["complete"]
    assert "uncertain_requests" in result["reasons"] and "outstanding_holds" in result["reasons"]


@pytest.mark.parametrize(("reason", "status"), [("length", "failed"), ("content_filter", "blocked")])
def test_settled_nonpatch_responses_are_graded_outcomes(reason, status):
    data = fixture()
    row = data["rows"][-1]
    row.update(status=status, public_test_result="failed", first_attempt_success=False,
               final_success=False, hidden_test_result="not_run", hidden_test_success=None,
               valid_responses=0)
    row["requests"][0].update(outcome=reason, finish_reason=reason)
    data["requests"][-1]["reason"] = reason
    result = audit(data)
    assert result["complete"] and result["api_requests"] == 84
    assert result["ungraded_public_passes"] == result["uncertain_requests"] == 0
