"""Test billing metadata at the actual v3 gateway boundary without any transport."""

import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from kvalue_v3.records import Request, checked, cost, request_counts, resources, totals  # noqa: E402
from kvalue_v3.runner import public_files  # noqa: E402
from kvalue_v3.telemetry import (  # noqa: E402
    CounterClient,
    PreDispatchStop,
    RejectedResponse,
    UncertainDispatch,
    reported_cost,
)

RECORD, _ = public_files("pydantic_name_email_quote")
USAGE = {"prompt_tokens": 500, "completion_tokens": 200,
         "completion_tokens_details": {"reasoning_tokens": 20}}


class Response:
    def __init__(self, info, *, text="fixture", uncertain=False):
        self.info = info
        self.text = text
        self.last_uncertain = uncertain

    def complete(self, messages):
        self.last_usage = self.info
        if isinstance(self.text, Exception):
            raise self.text
        return self.text


def test_reported_and_estimated_costs_have_independent_denominators():
    response = Response({**USAGE, "cost": Decimal("0.0007")})
    client = CounterClient(RECORD, "C2", response)
    client.complete([])
    tokens = totals(client.requests)
    assert tokens.reasoning_tokens == 20
    charges = cost(tokens, (1, 5), client.requests)
    assert charges.estimated_cost == 0.0015  # 200 output tokens already include reasoning.
    assert charges.actual_cost == 0.0007
    response.info = {"cost": 0.0002}
    client.complete([])
    charges = cost(totals(client.requests), (1, 5), client.requests)
    assert charges.estimated_cost is None and charges.actual_cost == 0.0009
    assert all(v is None for v in totals(client.requests).model_dump().values())


def test_accepted_text_without_confirmed_cost_stops_after_counting_the_response():
    client = CounterClient(RECORD, "C2", Response(USAGE, uncertain=True))
    with pytest.raises(UncertainDispatch):
        client.complete([])
    assert request_counts(client.requests) == {
        "api_requests": 1, "valid_responses": 1, "uncertain_requests": 1,
    }
    charges = cost(totals(client.requests), (1, 5), client.requests)
    assert charges.estimated_cost == 0.0015 and charges.actual_cost is None
    assert client.requests[0].billing_uncertain is True


@pytest.mark.parametrize("text", [" ", RuntimeError("private received text")])
def test_unusable_response_preserves_reported_usage_and_ignores_stale_metadata(text):
    response = Response({**USAGE, "cost": 0.001}, text=text)
    client = CounterClient(RECORD, "C2", response)
    with pytest.raises(RejectedResponse):
        client.complete([])
    request = client.requests[0]
    assert request.outcome == "call_error" and request.actual_cost == 0.001
    assert request.billing_uncertain is False and request.token_usage.input_tokens == 500
    assert "private" not in request.model_dump_json()
    # Simulate an older client leaving the same usage object after a network fault.
    response.text = TimeoutError()
    with pytest.raises(UncertainDispatch):
        client.complete([])
    assert client.requests[1].actual_cost is None
    assert client.requests[1].token_usage.input_tokens is None
    assert cost(totals(client.requests), (1, 5), client.requests).actual_cost is None


def test_preflight_limit_does_not_count_as_an_api_call():
    client = CounterClient(RECORD, "C2", Response(USAGE, text=PreDispatchStop()))
    with pytest.raises(PreDispatchStop):
        client.complete([])
    assert client.requests == [] and not client.providers


@pytest.mark.parametrize("bad", [None, True, -1, "0.1", float("nan"), float("inf"), 10**500])
def test_missing_or_invalid_cost_is_distinct_from_observed_zero(bad):
    assert reported_cost({"cost": bad}) is None
    assert reported_cost({"cost": 0}) == 0.0


def test_checked_totals_and_legacy_rows():
    legacy, row = json.loads((ROOT / "docs/kvalue_v3/synthetic.json").read_text(encoding="utf-8"))
    assert checked(legacy) == legacy
    for req, value in zip(row["requests"], [0.1, 0.2], strict=True):
        req.update(actual_cost=value, billing_uncertain=False)
    row["cost"]["actual_cost"] = 0.3
    assert checked(row) == row
    assert resources([row])["actual_cost"]["total"] == 0.3
    mixed = resources([legacy, row])
    assert mixed["actual_cost"] == {"observed": 1, "total": None, "mean": None}
    assert mixed["estimated_cost"]["observed"] == 2
    row["cost"]["actual_cost"] = 0.4
    with pytest.raises(ValueError, match="Invalid v3 result"):
        checked(row)


def test_unsent_request_cannot_have_a_charge():
    row = json.loads((ROOT / "docs/kvalue_v3/synthetic.json").read_text(encoding="utf-8"))[0]
    row["requests"][0].update(outcome="gateway_block", actual_cost=0.2)
    row["requests"][0]["exposure_metrics"]["gateway_blocks"] = 1
    row["requests"][0]["token_usage"] = dict.fromkeys(row["token_usage"])
    with pytest.raises(ValueError, match="unsent"):
        Request.model_validate(row["requests"][0])
