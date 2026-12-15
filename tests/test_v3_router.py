"""Exercise the pinned HTTP request path using only simulated transport and grading."""

import json
import socket
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from kvalue_v3 import simulation  # noqa: E402
from kvalue_v3.ledger import Ledger, LedgerError  # noqa: E402
from kvalue_v3.openrouter import (  # noqa: E402
    INPUT_LIMIT,
    MAXIMUM,
    NUSD,
    OUTPUT_LIMIT,
    RATES,
    Router,
    config,
    input_bound,
)
from kvalue_v3.plan import plan  # noqa: E402
from kvalue_v3.runner import evaluate  # noqa: E402
from kvalue_v3.telemetry import PreDispatchStop  # noqa: E402

JOB = plan()[0]
CHARGE = 1_500_000  # Fixture usage.cost = 0.0015 USD per reply.


@pytest.fixture(autouse=True)
def prohibit_network(monkeypatch):
    def prohibited(*args, **kwargs):
        pytest.fail("Unexpected network access")

    monkeypatch.setattr(socket, "getaddrinfo", prohibited)
    monkeypatch.setattr(socket.socket, "connect", prohibited)


def ledger(tmp_path, *, new=True, budget=NUSD):
    return Ledger(tmp_path / "state.sqlite", new=new, synthetic=True, config=config(),
                  commit="synthetic", image="synthetic", budget=budget)


def run_slot(state, scenario="first", alter=None):
    """Observe each request's durable reservation from an independent reader."""
    assert state.claim(JOB)
    mocked = simulation.transport(JOB, scenario)
    calls = []

    def respond(request):
        body = json.loads(request.content)
        messages = body.pop("messages")
        with closing(sqlite3.connect(state.path.as_uri() + "?mode=ro", uri=True)) as reader:
            reservation = reader.execute(
                "SELECT session, attempt, maximum_nusd FROM requests WHERE state='reserved'"
            ).fetchall()
        calls.append((body, request.method, str(request.url), "authorization" in request.headers,
                      request.extensions["timeout"], input_bound(messages), reservation))
        response = mocked.handle_request(request)
        if alter:
            return alter(response.json())
        return response

    client = Router(state, transport=httpx.MockTransport(respond))
    row, _ = evaluate(JOB, simulation.sandbox(JOB, scenario), client, rates=RATES)
    state.finish(row)
    assert row["synthetic"] and row["kind"] == "synthetic"
    assert len(calls) == row["api_requests"] == state.summary()["api_requests"]
    for attempt, (body, method, url, auth, timeout, bound, reservation) in enumerate(calls, 1):
        assert method == "POST" and url == "https://openrouter.ai/api/v1/chat/completions"
        assert not auth and set(timeout.values()) == {120}
        assert body == {
            "model": "anthropic/claude-haiku-5.5", "temperature": 0.1, "max_tokens": 8192,
            "provider": {
                "only": ["claude-on-aws"], "order": ["claude-on-aws"], "allow_fallbacks": False,
                "max_price": {"prompt": 0.1, "completion": 0.5, "request": 0},
            },
        }
        assert bound <= INPUT_LIMIT
        assert reservation == [(JOB["session_id"], attempt, MAXIMUM)]
    return client, row


@pytest.mark.parametrize(("scenario", "attempts", "status", "hidden"), [
    ("first", 1, "fixed", "passed"),
    ("retry", 2, "fixed", "passed"),
    ("all_wrong", 3, "failed", "not_run"),
    ("hidden_fail", 1, "fixed", "failed"),
    ("hidden_error", 1, "fixed", "infra_error"),
    ("missing_tokens", 1, "fixed", "passed"),
])
def test_route_reservations_settlement_and_grading(tmp_path, scenario, attempts, status, hidden):
    with ledger(tmp_path) as state:
        client, row = run_slot(state, scenario)
        summary = state.summary()
        assert not state.paused and client.stop is None
        assert row["status"] == status and row["hidden_test_result"] == hidden
        assert row["api_requests"] == row["valid_responses"] == attempts
        assert row["uncertain_requests"] == summary["held_nusd"] == 0
        assert summary["spent_nusd"] == CHARGE * attempts
        assert summary["remaining_nusd"] == NUSD - CHARGE * attempts
        assert all(r["state"] == "settled" and r["provider_ok"] for r in summary["requests"])
        assert row["cost"]["actual_cost"] == CHARGE * attempts / NUSD
        if scenario == "missing_tokens":
            assert all(value is None for value in row["token_usage"].values())
            assert row["cost"]["estimated_cost"] is None
        else:
            assert row["token_usage"]["reasoning_tokens"] == attempts * 20
            assert row["cost"]["estimated_cost"] == pytest.approx(0.00015 * attempts)


@pytest.mark.parametrize(("scenario", "reason", "charge", "provider_ok"), [
    ("timeout", "timeout", None, None),
    ("429", "http_429", None, None),
    ("500", "http_500", None, None),
    ("empty", "empty", CHARGE, True),
    ("wrong_provider", "provider_mismatch", CHARGE, False),
    ("missing_cost", "missing_cost", None, True),
])
def test_uncertain_dispatch_stops_every_slot_across_reopen(
    tmp_path, scenario, reason, charge, provider_ok,
):
    with ledger(tmp_path) as state:
        client, row = run_slot(state, scenario)
        assert row["api_requests"] == row["uncertain_requests"] == 1
        assert row["valid_responses"] == int(scenario == "missing_cost")
        assert row["status"] == "infra_error" and row["hidden_test_result"] == "not_run"
        assert row["cost"]["actual_cost"] == (charge / NUSD if charge is not None else None)
        assert client.stop == reason
        with pytest.raises(PreDispatchStop):
            client.complete([])
    with ledger(tmp_path, new=False) as state:
        info = state.summary()
        assert info["paused"] and info["pause_reason"] == reason
        assert info["rows"] == [row] and info["remaining_nusd"] == NUSD - MAXIMUM
        request, = info["requests"]
        assert request["state"] == "uncertain" and request["actual_nusd"] == charge
        assert request["provider_ok"] is provider_ok
        with pytest.raises(LedgerError):
            state.claim(plan()[1])


@pytest.mark.parametrize(("field", "value", "reason"), [
    ("model", "other", "model_mismatch"),
    ("provider", None, "provider_mismatch"),
    ("prompt_tokens", INPUT_LIMIT + 1, "token_limit"),
    ("completion_tokens", OUTPUT_LIMIT + 1, "token_limit"),
    ("prompt_tokens", True, "token_limit"),
    ("cost", -1, "missing_cost"),
    ("cost", (MAXIMUM + 1) / NUSD, "overcharge"),
    ("choices", [], "invalid_response"),
])
def test_rejected_response_never_reaches_grading(tmp_path, field, value, reason):
    def alter(data):
        target = data if field in data else data["usage"]
        target[field] = value
        return httpx.Response(200, json=data)

    with ledger(tmp_path) as state:
        client, row = run_slot(state, alter=alter)
        assert row["api_requests"] == row["uncertain_requests"] == 1
        assert row["hidden_test_result"] == "not_run" and row["status"] == "infra_error"
        assert state.paused and client.stop == state.summary()["pause_reason"] == reason
        if reason == "overcharge":
            assert state.summary()["spent_nusd"] == MAXIMUM + 1
            with pytest.raises(LedgerError):
                state.acknowledge()


def test_no_automatic_redirect_to_another_endpoint(tmp_path):
    def redirect(_):
        return httpx.Response(307, headers={"Location": "https://mock.invalid/other"})

    with ledger(tmp_path) as state:
        client, row = run_slot(state, alter=redirect)
        assert client.stop == "http_error"
        assert state.paused and row["api_requests"] == row["uncertain_requests"] == 1


def test_failed_durable_settlement_never_replays_an_observed_response(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("synthetic write failure")

    with ledger(tmp_path) as state:
        monkeypatch.setattr(state, "settle", fail)
        with pytest.raises(LedgerError):
            run_slot(state)
        request, = state.summary()["requests"]
        assert request["state"] == "reserved"
    with ledger(tmp_path, new=False) as state:
        assert state.paused and state.summary()["pause_reason"] == "interrupted"
        assert state.summary()["held_nusd"] == MAXIMUM
        state.acknowledge()
        assert not state.claim(JOB) and state.summary()["api_requests"] == 1


@pytest.mark.parametrize(("available", "sent"), [(MAXIMUM - 1, 0), (MAXIMUM + CHARGE - 1, 1)])
def test_budget_denied_before_initial_or_retry_request(tmp_path, available, sent):
    with ledger(tmp_path, budget=available) as state:
        client, row = run_slot(state, "retry")
        assert client.stop == "budget" and state.summary()["pause_reason"] == "budget"
        assert row["status"] == "infra_error" and row["uncertain_requests"] == 0
        assert row["api_requests"] == row["valid_responses"] == sent
        assert state.summary()["remaining_nusd"] == available - sent * CHARGE
        if not sent:
            assert row["requests"] == [] and not any(row["exposure_metrics"].values())


@pytest.mark.parametrize("change", [
    "transport", "temperature", "fallback", "numeric_false", "extra_provider", "output", "price",
    "model", "timeout", "stream", "ledger_config",
])
def test_mutated_route_is_rejected_before_any_dispatch(tmp_path, change):
    with ledger(tmp_path) as state:
        assert state.claim(JOB)
        client = Router(state, transport=simulation.transport(JOB))
        provider = client.extra_body["provider"]
        if change == "transport":
            client.transport = None
        elif change == "ledger_config":
            state.meta["config"]["provider"] = "other"
        elif change == "model":
            client.model = "other"
        elif change == "timeout":
            client.timeout = 240
        elif change == "output":
            client.extra_body["max_tokens"] = OUTPUT_LIMIT + 1
        elif change == "price":
            provider["max_price"]["completion"] *= 2
        elif change == "extra_provider":
            provider["only"].append("other")
        elif change in ("fallback", "numeric_false"):
            provider["allow_fallbacks"] = True if change == "fallback" else 0
        else:
            client.extra_body[change] = True
        with pytest.raises(ValueError):
            evaluate(JOB, simulation.sandbox(JOB), client, rates=RATES)
        assert state.summary()["api_requests"] == 0


def test_oversize_utf8_prompt_and_caller_overrides_cannot_reserve(tmp_path):
    with ledger(tmp_path) as state:
        assert state.claim(JOB)
        messages = [{"role": "user", "content": "가" * (INPUT_LIMIT // 2)}]
        assert input_bound(messages) > INPUT_LIMIT
        for body, overrides in [(messages, {}), ([], {"max_tokens": 1}), ([], {"stream": True})]:
            client = Router(state, transport=simulation.transport(JOB))
            with pytest.raises(PreDispatchStop):
                client.complete(body, **overrides)
        assert state.summary()["api_requests"] == 0
        with pytest.raises(ValueError):
            Router(state)
        with pytest.raises(ValueError):
            Router(state, transport=simulation.transport(JOB), key="synthetic-placeholder")
