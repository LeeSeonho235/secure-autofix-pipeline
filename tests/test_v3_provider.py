"""Standalone provider probe. No credentials, approval files, network or benchmark data."""

import json
import os
import socket
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import check_kvalue_v3_provider as probe  # noqa: E402
from kvalue_v3.openrouter import MAXIMUM, NUSD, URL, extra_body  # noqa: E402

SHA = "b" * 40
PRIVATE = "discard-this-synthetic-response"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    def prohibited(*args, **kwargs):
        pytest.fail("Unexpected network or credential access")

    monkeypatch.setattr(socket, "getaddrinfo", prohibited)
    monkeypatch.setattr(socket.socket, "connect", prohibited)
    monkeypatch.setattr(probe.getpass, "getpass", prohibited)
    monkeypatch.setattr(probe, "git", lambda *args: SHA if args[0] == "rev-parse" else "")
    monkeypatch.setattr(probe, "LIVE", tmp_path / "unused")


def create(tmp_path):
    return probe.Journal(tmp_path / probe.EXPERIMENT, SHA, synthetic=True, budget=NUSD)


def test_default_is_unapproved_and_simulation_is_isolated(capsys, tmp_path):
    assert probe.main([]) == 0
    template = json.loads(capsys.readouterr().out)
    assert template == probe.template(SHA)
    assert template["experiment_id"] == "v3-provider-v1" and template["max_requests"] == 1
    assert all(template[name] is None for name in ("approved_usd", "key_limit_usd", "key_limit_confirmed"))
    with pytest.raises(probe.Refused):
        probe.approved_limits(template, SHA)
    assert probe.main(["--simulate"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["synthetic"] and report["compatible"] and report["api_requests"] == 1
    assert report["actual_nusd"] == 2200 and report["actual_cost"] == 0.0000022
    assert report["spent_nusd"] == 2200 and report["held_nusd"] == 0
    assert report["remaining_nusd"] == NUSD - 2200
    assert report["prompt_tokens"] == 12 and report["completion_tokens"] == 2
    assert report["reasoning_tokens"] == 0 and report["response_seconds"] >= 0
    assert report["model_ok"] and report["provider_ok"] and report["finish_reason"] == "stop"
    assert not list(tmp_path.iterdir())


def test_no_payload_or_credential_arguments_and_no_ci_dispatch(monkeypatch, tmp_path):
    monkeypatch.setenv("CI", "true")
    for args in (["--live"], ["--simulate", "--live"], ["--live", "--key", PRIVATE],
                 ["--message", PRIVATE], ["--stdin"], ["--li"], ["--resume"]):
        with pytest.raises(probe.Refused):
            probe.main(args)
    assert not list(tmp_path.iterdir())


def test_local_only_policy_stops_before_any_authorization(monkeypatch, tmp_path):
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(probe.sys, "platform", "linux")
    monkeypatch.setattr(probe.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(probe.egress, "mode", lambda: "local_only")
    monkeypatch.setattr(probe, "private", lambda *args, **kwargs: pytest.fail("Read approval"))
    with pytest.raises(probe.Refused):
        probe.main(["--live"])
    assert not list(tmp_path.iterdir())


def test_separate_budget_key_limit_and_immutable_approval_fields():
    # In-memory fixture only. Never write an approval to disk.
    approved = dict(probe.template(SHA), approved_usd="0.01", key_limit_usd="0.0073728",
                    key_limit_confirmed=True)
    assert probe.approved_limits(approved, SHA) == (10_000_000, MAXIMUM)
    for override in (
        {"commit": "c" * 40}, {"experiment_id": "v3-model-v1"}, {"max_requests": 2},
        {"config": {}}, {"key_limit_usd": "0.007372799"}, {"key_limit_usd": "0.010000001"},
        {"approved_usd": "0"}, {"approved_usd": 1}, {"approved_usd": "NaN"},
        {"key_limit_confirmed": False}, {"key_limit_confirmed": 1}, {"extra": PRIVATE},
    ):
        with pytest.raises(probe.Refused):
            probe.approved_limits({**approved, **override}, SHA)


@pytest.mark.skipif(os.name != "posix", reason="Linux owner and mode checks")
def test_private_storage_and_symlink_rejection(tmp_path):
    path = tmp_path / "mode-test"
    path.touch(mode=0o600)
    probe.private(path)
    path.chmod(0o640)
    with pytest.raises(probe.Refused):
        probe.private(path)
    alias = tmp_path / "alias"
    alias.symlink_to(path)
    with pytest.raises(probe.Refused):
        probe.private(alias)


def run(tmp_path, handler):
    journal = create(tmp_path)
    calls = []

    def observe(request):
        body = json.loads(request.content)
        calls.append((str(request.url), request.method, "authorization" in request.headers,
                      body, probe.status(journal.directory)))
        return handler(request)

    transport = httpx.MockTransport(observe)
    report = probe.check_once(journal, transport=transport)
    with pytest.raises(probe.Refused):
        probe.check_once(journal, transport=transport)
    with pytest.raises(FileExistsError):
        create(tmp_path)
    (url, method, authorization, body, prior), = calls
    assert url == URL and method == "POST" and not authorization
    assert body == {**extra_body(), "model": "anthropic/claude-haiku-5.5", "temperature": 0.1,
                    "messages": [{"role": "user", "content": "Reply with the word ready."}]}
    assert prior["status"] == "interrupted" and prior["maximum_nusd"] == MAXIMUM
    assert prior["review_required"] and prior["api_requests"] is None
    assert prior["held_nusd"] == MAXIMUM and prior["spent_nusd"] == 0
    assert prior["actual_nusd"] is None and prior["remaining_nusd"] == NUSD - MAXIMUM
    assert report["api_requests"] == 1 and report == probe.status(journal.directory)
    assert sorted(p.name for p in journal.directory.iterdir()) == [
        "reservation.json", "result.json", "settlement.json",
    ]
    for path in journal.directory.iterdir():
        text = path.read_text(encoding="utf-8")
        assert PRIVATE not in text and probe.MESSAGE not in text and "Authorization" not in text
    return report


@pytest.mark.parametrize(("finish", "reason"), [
    ("stop", None), ("length", "length"), ("content_filter", "content_filter"),
    ("error", "provider_error"), ("tool_calls", "tool_calls"), (None, "finish_null"),
    ("absent", "finish_missing"), (PRIVATE, "finish_unknown"),
])
def test_finish_reason_is_checked_and_response_text_discarded(tmp_path, finish, reason):
    def reply(request):
        data = probe.mock_reply(request).json()
        choice = data["choices"][0]
        choice["message"]["content"] = PRIVATE
        if finish == "absent":
            del choice["finish_reason"]
        else:
            choice["finish_reason"] = finish
        return httpx.Response(200, json=data)

    report = run(tmp_path, reply)
    assert report["compatible"] == (reason is None) and report["reason"] == reason
    assert report["actual_nusd"] == 2200 and not report["billing_uncertain"]
    assert report["spent_nusd"] == 2200 and report["held_nusd"] == 0


@pytest.mark.parametrize(("change", "reason"), [
    ({"model": PRIVATE}, "model_mismatch"), ({"provider": PRIVATE}, "provider_mismatch"),
    ({"error": {"message": PRIVATE}}, "provider_error"), ({"choices": []}, "invalid_response"),
    ({"usage": {}}, "missing_cost"), ({"usage": {"cost": 0.00001}}, "incomplete_usage"),
    ({"usage": {"cost": 1}}, "overcharge"),
    ({"usage": {"cost": 0, "prompt_tokens": 10, "completion_tokens": 1, "reasoning_tokens": 2}},
     "incomplete_usage"),
])
def test_inconsistent_or_missing_metadata_is_not_compatible(tmp_path, change, reason):
    def reply(request):
        return httpx.Response(200, json={**probe.mock_reply(request).json(), **change})

    report = run(tmp_path, reply)
    assert not report["compatible"] and report["reason"] == reason
    assert report["review_required"] and report["billing_uncertain"] == (reason == "missing_cost")
    assert report["held_nusd"] == (MAXIMUM if reason == "missing_cost" else 0)


@pytest.mark.parametrize(("code", "reason"), [(429, "http_429"), (500, "http_500"), (None, "timeout")])
def test_one_transport_error_requires_manual_inspection(tmp_path, code, reason):
    def error(request):
        if code:
            return httpx.Response(code, text=PRIVATE)
        raise httpx.ReadTimeout(PRIVATE, request=request)

    report = run(tmp_path, error)
    assert report["reason"] == reason and report["actual_cost"] is None
    assert report["billing_uncertain"] and report["review_required"]
    assert report["held_nusd"] == MAXIMUM and report["spent_nusd"] == 0


def test_interruption_after_reservation_never_allows_a_second_dispatch(tmp_path):
    def interrupt(_):
        raise KeyboardInterrupt

    journal = create(tmp_path)
    with pytest.raises(KeyboardInterrupt):
        probe.check_once(journal, transport=httpx.MockTransport(interrupt))
    assert probe.status(journal.directory)["status"] == "interrupted"
    with pytest.raises(FileExistsError):
        create(tmp_path)
    with pytest.raises(probe.Refused):
        journal.reserve(MAXIMUM)


def test_result_write_failure_preserves_charge_and_blocks_resend(tmp_path, monkeypatch):
    original = probe.write_once

    def write(path, data):
        if path.name == "result.json":
            raise OSError
        original(path, data)

    monkeypatch.setattr(probe, "write_once", write)
    journal = create(tmp_path)
    with pytest.raises(OSError):
        probe.check_once(journal, transport=httpx.MockTransport(probe.mock_reply))
    report = probe.status(journal.directory)
    assert report["status"] == "interrupted" and report["review_required"]
    assert report["actual_nusd"] == 2200 and report["api_requests"] == 1
    with pytest.raises(FileExistsError):
        create(tmp_path)
