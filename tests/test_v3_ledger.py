"""Billing and crash recovery tests with fake charges and no network."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from kvalue_v3.ledger import BudgetExceeded, Ledger, LedgerError  # noqa: E402
from kvalue_v3.plan import plan  # noqa: E402

JOBS = plan()
DOLLAR = 1_000_000_000
OPTIONS = dict(synthetic=True, commit="synthetic", image="synthetic", budget=DOLLAR,
               config={"provider": "synthetic", "model": JOBS[0]["model"]})


def ledger(path, new=False, **kwargs):
    return Ledger(path, new=new, **{**OPTIONS, **kwargs})


def result(i=0, amount=30):
    row = json.loads((ROOT / "docs/kvalue_v3/synthetic.json").read_text(encoding="utf-8"))[0]
    row.update({k: JOBS[i][k] for k in ("bug_id", "condition", "repetition")})
    row["api_requests"] = row["valid_responses"] = 1
    row["uncertain_requests"] = 0
    row["cost"]["actual_cost"] = row["requests"][0]["actual_cost"] = amount / DOLLAR
    return row


def run_slot(state, i):
    assert state.claim(JOBS[i])
    assert state.reserve(100) == 1
    state.settle(30, provider_ok=True)
    state.finish(result(i))


def test_strict_start_pause_inspect_resume_and_reuse(tmp_path):
    path = tmp_path / "상태 file.sqlite"
    with pytest.raises(LedgerError), ledger(path):
        pass
    assert not list(tmp_path.iterdir())
    with ledger(path, new=True) as state:
        with pytest.raises(LedgerError):
            state.claim(JOBS[2])
        run_slot(state, 0)
        state.pause()
        with pytest.raises(LedgerError):
            state.claim(JOBS[1])
        assert state.summary()["pause_reason"] == "manual"
    original = path.read_bytes()
    with ledger(path, inspect=True) as state:
        assert state.summary()["pause_reason"] == "manual"
        with pytest.raises(LedgerError):
            state.acknowledge()
    assert original == path.read_bytes()
    with pytest.raises(LedgerError), ledger(path, new=True):
        pass
    with ledger(path) as state:
        assert not state.paused and not state.claim(JOBS[0])
        run_slot(state, 1)
        summary = state.summary()
        assert summary["executed"] == summary["reused"] == 1
        assert summary["completed"] == summary["api_requests"] == 2
        assert summary["spent_nusd"] == 60 and summary["held_nusd"] == 0
        assert summary["missing"] == 82
        assert summary["config"] == OPTIONS["config"]


@pytest.mark.parametrize("override", [
    {"budget": DOLLAR + 1}, {"commit": "b" * 40}, {"image": "sha256:" + "c" * 64},
    {"config": {"provider": "changed", "model": JOBS[0]["model"]}},
    {"config": {"model": "changed", "provider": "synthetic"}},
    {"synthetic": False}, {"restore_sha256": "0" * 64},
])
def test_checkpoint_identity_is_immutable(tmp_path, override):
    path = tmp_path / "state"
    with ledger(path, new=True):
        pass
    with pytest.raises(LedgerError), ledger(path, **override):
        pass


@pytest.mark.parametrize("lost", ["", ".lock", ".sha256"])
def test_missing_checkpoint_part_blocks_resume_and_new(tmp_path, lost):
    path = tmp_path / "state"
    with ledger(path, new=True) as state:
        run_slot(state, 0)
    Path(str(path) + lost).unlink()
    for new in (False, True):
        with pytest.raises(LedgerError), ledger(path, new=new):
            pass


def test_plain_rollback_rejected_and_import_requires_exact_synthetic_digest(tmp_path):
    path = tmp_path / "first"
    with ledger(path, new=True) as state:
        snapshot = path.read_bytes()
        run_slot(state, 0)
        state.pause()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    other = tmp_path / "second"
    shutil.copyfile(path, other)
    with pytest.raises(LedgerError), ledger(other):
        pass
    with pytest.raises(LedgerError), ledger(other, restore_sha256="0" * 64):
        pass
    with pytest.raises(LedgerError), ledger(other, synthetic=False, commit="b" * 40,
                                          image="sha256:" + "c" * 64, restore_sha256=digest):
        pass
    with ledger(other, restore_sha256=digest) as state:
        assert not state.claim(JOBS[0])
        run_slot(state, 1)
        assert state.summary()["reused"] == 1
    path.write_bytes(snapshot)
    with pytest.raises(LedgerError), ledger(path):
        pass


def test_second_writer_cannot_claim_even_during_grading(tmp_path):
    path = tmp_path / "state"
    with ledger(path, new=True) as state:
        assert state.claim(JOBS[0])
        for new in (False, True):
            with pytest.raises(LedgerError), ledger(path, new=new):
                pass


def test_reservation_survives_abrupt_process_exit(tmp_path):
    path = tmp_path / "state"
    code = """
import os, sys, json
from pathlib import Path
from kvalue_v3.ledger import Ledger
from kvalue_v3.plan import plan
with Ledger(Path(sys.argv[1]), new=True, **json.loads(sys.argv[2])) as state:
    state.claim(plan()[0])
    state.reserve(400)
    os._exit(17)
"""
    child = subprocess.run([sys.executable, "-c", code, str(path), json.dumps(OPTIONS)],
                           env={**os.environ, "PYTHONPATH": str(ROOT / "scripts")},
                           timeout=30, check=False)
    assert child.returncode == 17
    with ledger(path) as state:
        assert state.paused and state.summary()["uncertain_requests"] == 1
        assert state.summary()["lost_sessions"] == [JOBS[0]["session_id"]]
        with pytest.raises(LedgerError):
            state.claim(JOBS[1])
        state.acknowledge()
        assert not state.claim(JOBS[0])
        assert state.summary()["remaining_nusd"] == DOLLAR - 400
        assert state.summary()["acknowledged_sessions"] == [JOBS[0]["session_id"]]
        run_slot(state, 1)
        assert state.summary()["held_nusd"] == 400


def test_failure_to_save_result_never_resends_settled_request(tmp_path):
    path = tmp_path / "state"
    with ledger(path, new=True) as state:
        assert state.claim(JOBS[0])
        state.reserve(100)
        state.settle(30)
        with pytest.raises(ValueError):
            state.finish(dict(result(), raw="do-not-persist"))
    assert b"do-not-persist" not in path.read_bytes()
    with ledger(path) as state:
        assert state.paused and state.summary()["spent_nusd"] == 30
        assert state.summary()["uncertain_requests"] == 0
        state.acknowledge()
        assert not state.claim(JOBS[0])
        run_slot(state, 1)


def test_failure_between_reservation_and_seal_is_hard_stop(tmp_path, monkeypatch):
    path = tmp_path / "state"
    with ledger(path, new=True) as state:
        assert state.claim(JOBS[0])

        def disk_full():
            raise OSError("synthetic disk full")

        monkeypatch.setattr(state, "_seal", disk_full)
        with pytest.raises(OSError):
            state.reserve(100)
    with pytest.raises(LedgerError), ledger(path):
        pass


def test_anchor_lost_during_run_blocks_reservation(tmp_path):
    with ledger(tmp_path / "state", new=True) as state:
        state.claim(JOBS[0])
        state.anchor.unlink()
        with pytest.raises(LedgerError):
            state.reserve(100)
        assert state.summary()["api_requests"] == 0


def test_no_dispatch_at_one_nano_over_budget(tmp_path):
    path = tmp_path / "state"
    with ledger(path, new=True) as state:
        state.claim(JOBS[0])
        state.reserve(DOLLAR)
        state.settle(1)
        with pytest.raises(BudgetExceeded):
            state.reserve(DOLLAR)
        assert state.paused and state.summary()["api_requests"] == 1
        state.finish(result(amount=1))
    with ledger(path) as state:
        assert state.summary()["pause_reason"] == "budget"
        with pytest.raises(LedgerError):
            state.acknowledge()


@pytest.mark.parametrize(("amount", "flags", "reason", "held"), [
    (None, {}, "missing_cost", 100),
    (None, {"uncertain": True, "reason": "timeout"}, "timeout", 100),
    (20, {"provider_ok": False}, "provider_mismatch", 80),
    (110, {}, "overcharge", 0),
])
def test_uncertain_billing_holds_at_least_maximum(tmp_path, amount, flags, reason, held):
    path = tmp_path / "state"
    with ledger(path, new=True) as state:
        state.claim(JOBS[0])
        state.reserve(100)
        state.settle(amount, **flags)
        assert state.paused
        with pytest.raises(LedgerError):
            state.reserve(1)
    with ledger(path) as state:
        assert state.summary()["pause_reason"] == reason
        if reason == "overcharge":
            with pytest.raises(LedgerError):
                state.acknowledge()
        else:
            state.acknowledge()
        assert state.summary()["held_nusd"] == held
        assert state.summary()["spent_nusd"] == (amount or 0)


def test_invalid_reservations_duplicate_settlement_and_fourth_attempt(tmp_path):
    with ledger(tmp_path / "state", new=True) as state:
        with pytest.raises(LedgerError):
            state.reserve(10)
        state.claim(JOBS[0])
        for invalid in (0, -1, True, 1.0, 2**63):
            with pytest.raises(LedgerError):
                state.reserve(invalid)
        for i in range(3):
            assert state.reserve(10) == i + 1
            with pytest.raises(LedgerError):
                state.reserve(10)
            state.settle(5, provider_ok=True)
            with pytest.raises(LedgerError):
                state.settle(5)
        with pytest.raises(LedgerError):
            state.reserve(10)
