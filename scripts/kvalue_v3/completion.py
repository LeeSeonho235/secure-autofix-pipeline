"""Read-only completion audit for an experiment ledger, independent of CLI exit status."""

from __future__ import annotations

import hashlib
from decimal import ROUND_CEILING, Decimal

from .billing import TERMINAL
from .openrouter import MODEL, NUSD, PROVIDER
from .plan import plan
from .records import checked, money_total
from .stats import analyze

_PROVIDER_HASH = "p-" + hashlib.sha256(PROVIDER.encode()).hexdigest()[:16]


def _model_only(summary, rows):
    config = summary["config"]
    return (
        summary["synthetic"] is False and summary["experiment_id"] == "v3-model-v1"
        and config["model"] == MODEL and config["provider"] == PROVIDER
        and bool(rows and summary["requests"])
        and all(req["provider_ok"] is True for req in summary["requests"])
        and all(
            row["experiment_id"] == summary["experiment_id"] and row["kind"] == "model"
            and row["synthetic"] is False and row["model"] == MODEL
            # Local gateway blocks have no response from which to learn a provider.
            and row.get("provider") == (_PROVIDER_HASH if row["api_requests"] else None)
            for row in rows
        )
    )


def _billing(summary, rows):
    # A crash can leave a durable reservation or a charge without any result row.
    # Always reconcile the entire ledger before comparing the surviving rows.
    requests = summary["requests"]
    spent = sum(r["actual_nusd"] or 0 for r in requests)
    pending = [r for r in requests if r["state"] != "settled"]
    held = sum(max(0, r["maximum_nusd"] - (r["actual_nusd"] or 0)) for r in pending)
    budget = summary["budget_nusd"]
    remaining = budget - spent - held
    balanced = (
        type(budget) is int and budget > 0 and remaining >= 0
        and summary["api_requests"] == len(requests)
        and summary["uncertain_requests"] == len(pending)
        and summary["spent_nusd"] == spent and summary["held_nusd"] == held
        and summary["remaining_nusd"] == remaining
        and all(type(r["maximum_nusd"]) is int and r["maximum_nusd"] > 0
                and r["state"] in ("settled", "reserved", "uncertain")
                and ((r["actual_nusd"] is None and r["state"] != "settled")
                     or (type(r["actual_nusd"]) is int and 0 <= r["actual_nusd"] <= r["maximum_nusd"]))
                for r in requests)
    )
    observed = []
    for row in rows:
        session = f"{row['bug_id']}-{row['condition']}-{row['repetition']}"
        for req in row["requests"]:
            if req["outcome"] not in ("gateway_block", "preview"):
                observed.append((session, req))
    surviving = [r for r in requests if r["session"] not in summary["lost_sessions"]]
    finishes_verified = bool(observed) and len(observed) == len(requests) == len(surviving)
    if len(observed) != len(surviving):
        balanced = False
    else:
        for (session, req), entry in zip(observed, surviving, strict=True):
            cost = req.get("actual_cost")
            amount = (None if cost is None else
                      int((Decimal(str(cost)) * NUSD).to_integral_value(rounding=ROUND_CEILING)))
            if (session, req["attempt"], amount) != (entry["session"], entry["attempt"], entry["actual_nusd"]):
                balanced = False
            # Legacy rows remain analyzable but cannot certify the new finish policy.
            reason = entry["reason"]
            expected = ("returned", "stop") if reason is None else (reason, reason)
            if ((reason is not None and reason not in TERMINAL)
                    or (req["outcome"], req.get("finish_reason")) != expected):
                finishes_verified = False
    return {
        "budget_nusd": budget, "spent_nusd": spent, "held_nusd": held,
        "remaining_nusd": remaining, "api_requests": len(requests),
        "uncertain_requests": len(pending),
        "unpriced_requests": sum(r["actual_nusd"] is None for r in requests),
        "ledger_balanced": balanced, "finishes_verified": finishes_verified,
        # The reported USD total cannot be inferred from rounded reservations.
        "reported_cost_usd": (money_total([req.get("actual_cost") for _, req in observed])
                              if len(observed) == len(requests) else None),
    }


def audit(summary: dict) -> dict:
    """Summarize evidence from Ledger.summary() without any dispatch or state changes."""
    rows = summary["rows"]
    try:
        stats_complete = bool(rows) and analyze([checked(r) for r in rows])["groups"]["all"]["complete"]
    except ValueError:
        # A mixed experiment, duplicate or invalid observation cannot establish completion.
        stats_complete = False
    planned = len(plan())
    model_only = _model_only(summary, rows)
    errors = sum(r["status"] == "infra_error" for r in rows)
    hidden_errors = sum(r["hidden_test_result"] == "infra_error" for r in rows)
    ungraded = sum(r["final_success"] is True and r["hidden_test_result"] not in ("passed", "failed")
                   for r in rows)
    billing = _billing(summary, rows)
    problems = {
        "not_model": not model_only,
        "paused": summary["paused"] or summary["pause_reason"] is not None,
        "missing": summary["missing"] != 0,
        "lost_sessions": bool(summary["lost_sessions"]),
        "infra_errors": errors or summary["infra_errors"],
        "hidden_infra_errors": hidden_errors or summary.get("hidden_infra_errors", 0),
        "ungraded_public_passes": ungraded,
        "stats_incomplete": not stats_complete or len(rows) != planned,
        "uncertain_requests": billing["uncertain_requests"],
        "unpriced_requests": billing["unpriced_requests"],
        "outstanding_holds": billing["held_nusd"],
        "ledger_mismatch": not billing["ledger_balanced"],
        "unverified_finish": not billing["finishes_verified"],
    }
    reasons = [reason for reason, present in problems.items() if present]
    return {
        "complete": not reasons, "stats_complete": stats_complete,
        "model_only": model_only, "reasons": reasons,
        "planned": planned, "recorded": len(rows), "missing": summary["missing"],
        "lost_sessions": list(summary["lost_sessions"]), "infra_errors": errors,
        "hidden_infra_errors": hidden_errors, "ungraded_public_passes": ungraded,
        **billing,
    }
