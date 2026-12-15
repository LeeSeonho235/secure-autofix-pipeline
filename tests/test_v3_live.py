"""Exercise the operator interface without credentials, paid clients or model results."""

import hashlib
import json
import os
import shutil
import socket
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / d) for d in ("scripts", "docker")]

import run_kvalue_v3 as cli  # noqa: E402
from kvalue_v3 import simulation  # noqa: E402
from kvalue_v3.ledger import LedgerError  # noqa: E402
from kvalue_v3.openrouter import MAXIMUM, NUSD  # noqa: E402
from kvalue_v3.plan import plan  # noqa: E402
from v3_phase4 import summarize  # noqa: E402

COMMIT = "b" * 40
IMAGE = "sha256:" + "d" * 64


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Network or credential access")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(cli.getpass, "getpass", forbidden)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def options(db, out):
    return ["--simulate", "--state", str(db), "--out", str(out)]


def test_default_dry_run_and_explicit_modes(capsys, monkeypatch):
    assert cli.main([]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["mode"] == "dry-run" and preview["approved_usd"] is None
    assert preview["max_plan_nusd"] == 252 * MAXIMUM == 1_857_945_600
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    for args in (["new"], ["resume"], ["new", "--live"], ["resume", "--live"],
                 ["new", "--simulate"], ["resume", "--live", "--restore-sha256", "0" * 64]):
        with pytest.raises(cli.Refused):
            cli.main(args)
    with pytest.raises(SystemExit):
        cli.main(["new", "--live", "--simulate"])


def test_local_only_policy_blocks_before_new_or_resume(monkeypatch):
    monkeypatch.setenv("EGRESS_MODE", "local_only")
    for mode in ("new", "resume"):
        with pytest.raises(cli.Refused, match="Local-only"):
            cli.main([mode, "--live"])


@pytest.mark.parametrize("problem", ["timeout", "missing", "malformed"])
def test_no_retry_or_next_slot_after_unusable_public_check(tmp_path, monkeypatch, problem):
    original = simulation.SyntheticSandbox.run
    count = 0

    def disrupt(self, *args, **kwargs):
        nonlocal count
        count += 1
        result = original(self, *args, **kwargs)
        if count == 2:
            if problem == "timeout":
                result.timed_out = True
            else:
                result.reports = {} if problem == "missing" else {"junit.xml": "<broken"}
        return result

    monkeypatch.setattr(simulation, "scenario_for", lambda job: "retry")
    monkeypatch.setattr(simulation.SyntheticSandbox, "run", disrupt)
    out = tmp_path / "run.json"
    assert cli.main(["new", *options(tmp_path / "state.sqlite", out), "--limit", "2"]) == 1
    summary = read(out)
    assert count == 2 and summary["executed"] == summary["api_requests"] == 1
    assert summary["pause_reason"] == "public_infra" and summary["uncertain_requests"] == 0
    assert summary["rows"][0]["status"] == "infra_error"


@pytest.mark.parametrize("value", [None, True, 1.0, "", "0", "-1", "1e2", "1.0000000001", "NaN", "inf"])
def test_requires_separate_positive_explicit_live_approval(value):
    doc = cli.approval_template(COMMIT, IMAGE)
    with pytest.raises(cli.Refused):
        cli.approved_budget(dict(doc, approved_usd=value), doc)


def test_approval_binds_price_plan_code_and_image():
    doc = cli.approval_template(COMMIT, IMAGE)
    signed = dict(doc, approved_usd="0.51")
    assert cli.approved_budget(signed, doc) == 510_000_000
    for key in ("plan_hash", "config", "config_hash", "synthetic", "image", "commit", "experiment_id"):
        with pytest.raises(cli.Refused):
            cli.approved_budget({**signed, key: "different"}, doc)


@pytest.mark.skipif(os.name != "posix", reason="Live storage is Linux only")
def test_single_use_authorization_survives_loss_of_sqlite(tmp_path, monkeypatch):
    local = tmp_path / "private"
    local.mkdir(mode=0o700)
    monkeypatch.setattr(cli, "LIVE", local)
    monkeypatch.setattr(cli, "command", lambda *args: "")
    with pytest.raises(cli.Refused):
        cli.authorize("new", COMMIT, IMAGE)
    doc = dict(cli.approval_template(COMMIT, IMAGE), approved_usd="0.019")
    (local / "approval.json").write_text(json.dumps(doc), encoding="utf-8")
    path, budget = cli.authorize("new", COMMIT, IMAGE)
    assert budget == 19_000_000 and not path.exists()
    assert cli.authorize("resume", COMMIT, IMAGE) == (path, budget)
    with pytest.raises(cli.Refused):
        cli.authorize("new", COMMIT, IMAGE)
    with pytest.raises(LedgerError), cli.Ledger(path, new=False, synthetic=False, config=cli.config(),
                                               commit=COMMIT, image=IMAGE, budget=budget):
        pass


def test_billing_review_is_specific_and_never_retries(tmp_path, monkeypatch):
    db, out = tmp_path / "state.sqlite", tmp_path / "run.json"
    args = options(db, out)
    normal = simulation.transport
    monkeypatch.setattr(simulation, "transport", lambda j: normal(j, "timeout"))
    assert cli.main(["new", *args]) == 1
    assert read(out)["pause_reason"] == "timeout"
    monkeypatch.setattr(simulation, "transport", normal)
    assert cli.main(["resume", *args]) == 1
    assert read(out)["api_requests"] == 1
    with pytest.raises(cli.Refused):
        cli.main(["resume", *args, "--acknowledge", plan()[1]["session_id"]])
    assert cli.main(["resume", *args, "--acknowledge", plan()[0]["session_id"], "--limit", "1"]) == 0
    data = read(out)
    assert data["reused"] == 1 and data["executed"] == 1
    assert data["api_requests"] == 3 and data["uncertain_requests"] == 1
    assert data["held_nusd"] == MAXIMUM and data["remaining_nusd"] == NUSD - MAXIMUM - 3_000_000
    assert data["rows"][0]["status"] == "infra_error"


@pytest.mark.parametrize(("finish", "status"), [("length", "failed"), ("content_filter", "blocked")])
def test_terminal_response_consumes_one_slot(tmp_path, monkeypatch, finish, status):
    original = simulation.transport

    def transport(job):
        base = original(job, "first")

        def send(request):
            data = base.handle_request(request).json()
            if job == plan()[0]:
                data["choices"][0]["finish_reason"] = finish
            return httpx.Response(200, json=data)

        return httpx.MockTransport(send)

    monkeypatch.setattr(simulation, "transport", transport)
    out = tmp_path / "summary.json"
    args = options(tmp_path / "state.sqlite", out)
    assert cli.main(["new", *args, "--limit", "2"]) == 0
    result = read(out)
    assert result["api_requests"] == 2 and result["uncertain_requests"] == 0
    assert [row["status"] for row in result["rows"]] == [status, "fixed"]
    assert not result["research"]["complete"] and result["research"]["ledger_balanced"]
    assert result["research"]["finishes_verified"] and result["research"]["missing"] == 82


def test_transfer_and_replay(tmp_path):
    db, out = tmp_path / "state.sqlite", tmp_path / "run.json"
    args = options(db, out)
    with pytest.raises(LedgerError):
        cli.main(["resume", *args])
    assert not db.exists()
    assert cli.main(["new", *args, "--limit", "17"]) == 0
    first = read(out)
    assert first["executed"] == 17 and first["api_requests"] == 27
    with pytest.raises(LedgerError):
        cli.main(["new", *args])
    assert cli.main(["status", *args]) == 0
    assert read(out)["paused"] and read(out)["executed"] == 0
    second = tmp_path / "next.sqlite"
    shutil.copyfile(db, second)
    args = options(second, out)
    with pytest.raises(LedgerError):
        cli.main(["resume", *args])
    digest = hashlib.sha256(db.read_bytes()).hexdigest()
    assert cli.main(["resume", *args, "--restore-sha256", digest]) == 0
    result = read(out)
    assert result["rows"][:17] == first["rows"]
    assert result["rows"] == read(out.with_suffix(".rows.json"))
    assert cli.main(["resume", *args]) == 0
    replay = read(out)
    assert replay["executed"] == 0 and replay["reused"] == 84
    assert replay["rows"] == result["rows"] and replay["api_requests"] == 135
    assert result["held_nusd"] == 0 and result["spent_nusd"] == 202_500_000
    assert b"### FILE:" not in second.read_bytes()

    # Exercise report validation with an in-memory fixture. Only Actions runs real Docker.
    assert cli.main(["new", *options(tmp_path / "fixture.sqlite", out), "--limit", "3"]) == 0
    fixture = dict(read(out), image=IMAGE)
    params = dict(commit=result["commit"], checkpoint=digest, first_host="1" * 64,
                  second_host="2" * 64, image=IMAGE)
    report = summarize(result, replay, fixture, **params)
    assert report["resumed"]["new_requests"] == 108
    assert report["resumed"]["run_rates"]["public_hidden_success"]["numerator"] == 34
    assert report["resumed"]["resources"]["estimated_cost"]["total"] == pytest.approx(.02025)
    for key in ("synthetic", "commit", "requests", "config_hash", "plan_hash", "rows"):
        with pytest.raises((ValueError, TypeError)):
            summarize(dict(result, **{key: []}), replay, fixture, **params)
    with pytest.raises(ValueError):
        summarize(result, replay, fixture, **dict(params, second_host=params["first_host"]))
