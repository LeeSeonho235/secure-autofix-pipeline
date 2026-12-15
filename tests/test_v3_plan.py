"""Synthetic callbacks exercise checkpoint safety without requests or repairs."""

import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from kvalue_v3.plan import inspect_progress, plan, resume, validate_plan  # noqa: E402

EXPERIMENT = "v3-synthetic-v1"
FIELDS = ("experiment_id", "bug_id", "condition", "repetition", "status", "synthetic")


def simulate(job):
    return dict(job, experiment_id=EXPERIMENT, status="fixed", synthetic=True, raw="discard-me")


def sanitize(row):
    return {k: row[k] for k in FIELDS}


def test_full_rotated_plan():
    jobs = plan()
    validate_plan(jobs)
    manifest = ROOT / "benchmarks/repair/kvalue_v3/manifest.json"
    ids = [b["path"] for b in json.loads(manifest.read_text(encoding="utf-8"))["bugs"]]
    rotations = [
        ("C0", "C2", "C2v", "C6"),
        ("C2", "C2v", "C6", "C0"),
        ("C2v", "C6", "C0", "C2"),
    ]
    assert [(j["bug_id"], j["condition"], j["repetition"]) for j in jobs] == [
        (bid, cond, rep) for bid in ids for rep, order in enumerate(rotations, 1) for cond in order
    ]
    assert len({j["session_id"] for j in jobs}) == len(jobs) == 84
    assert all(j["max_attempts"] == 3 and j["model"] == "anthropic/claude-haiku-5.5" for j in jobs)
    assert plan() == jobs


def test_refuse_noncanonical_plan_before_dispatch(tmp_path):
    jobs = plan()
    for bad in (
        jobs[1:],
        jobs[:-1] + jobs[:1],
        jobs[::-1],
        [dict(jobs[0], repetition=True), *jobs[1:]],
        [dict(jobs[0], max_attempts=4), *jobs[1:]],
    ):
        with pytest.raises(ValueError):
            resume(tmp_path / "bad.db", bad, pytest.fail, sanitize, experiment_id=EXPERIMENT)
    assert not (tmp_path / "bad.db").exists()


def test_resume_skips_uncertain_and_infrastructure_records(tmp_path):
    path, jobs = tmp_path / "상태 file.db", plan()
    calls = []

    def interrupt(job):
        calls.append(job["session_id"])
        if len(calls) == 3:
            raise KeyboardInterrupt()
        return dict(simulate(job), status="infra_error" if len(calls) == 1 else "fixed")

    assert inspect_progress(path, jobs, sanitize, experiment_id=EXPERIMENT)["missing"] == 84
    assert not path.exists()
    with pytest.raises(KeyboardInterrupt):
        resume(path, jobs, interrupt, sanitize, experiment_id=EXPERIMENT)
    state = inspect_progress(path, jobs, sanitize, experiment_id=EXPERIMENT)
    assert state["missing"] == 81
    assert state["completed"] == state["infra_errors"] == state["uncertain"] == 1
    assert state["uncertain_sessions"] == [jobs[2]["session_id"]]
    assert state["missing_sessions"] == [j["session_id"] for j in jobs[3:]]
    result = resume(path, jobs, interrupt, sanitize, experiment_id=EXPERIMENT)
    assert result["executed"] == 81 and result["reused"] == 2
    assert result["completed"] == 82 and result["missing"] == 0 and result["uncertain"] == 1
    assert calls == [j["session_id"] for j in jobs]
    again = resume(path, jobs, pytest.fail, sanitize, experiment_id=EXPERIMENT)
    assert again["rows"] == result["rows"]
    assert again["executed"] == 0 and again["reused"] == 83
    assert b"discard-me" not in path.read_bytes()


def test_claim_is_committed_before_a_second_worker_dispatches(tmp_path):
    path, jobs = tmp_path / "same.db", plan()
    calls = []

    def worker(job):
        calls.append(job["session_id"])
        if len(calls) == 1:
            second = resume(path, jobs, worker, sanitize, experiment_id=EXPERIMENT)
            assert second["executed"] == 83 and second["uncertain"] == 1
        return simulate(job)

    result = resume(path, jobs, worker, sanitize, experiment_id=EXPERIMENT)
    assert result["executed"] == 1 and result["reused"] == 83
    assert len(calls) == len(set(calls)) == 84
    assert result["rows"] == [sanitize(simulate(j)) for j in jobs]
    with pytest.raises(ValueError, match="mismatch"):
        resume(path, jobs, pytest.fail, sanitize, experiment_id="v3-model-v1")


def test_fail_closed_on_private_errors_or_wrong_result(tmp_path):
    def fail(_):
        raise ValueError("discard-me")

    jobs = plan()
    for i, (execute, validate, error) in enumerate(
        [
            (fail, sanitize, RuntimeError),
            (simulate, fail, ValueError),
            (lambda j: dict(simulate(j), condition="C6"), sanitize, ValueError),
            (simulate, lambda r: dict(sanitize(r), experiment_id="other"), ValueError),
        ]
    ):
        path = tmp_path / f"{i}.db"
        with pytest.raises(error) as info:
            resume(path, jobs, execute, validate, experiment_id=EXPERIMENT)
        assert "discard-me" not in str(info.value)
        assert b"discard-me" not in path.read_bytes()
        assert inspect_progress(path, jobs, sanitize, experiment_id=EXPERIMENT)["uncertain"] == 1


def test_recheck_persisted_identity_before_processing_remaining_jobs(tmp_path):
    jobs, path = plan(), tmp_path / "mismatch.db"
    resume(path, jobs, simulate, sanitize, experiment_id=EXPERIMENT)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM runs WHERE session = ?", (jobs[0]["session_id"],))
        db.execute(
            "UPDATE runs SET payload = ? WHERE session = ?",
            (json.dumps(sanitize(simulate(jobs[0]))), jobs[1]["session_id"]),
        )
    with pytest.raises(ValueError, match="Invalid experiment result"):
        resume(path, jobs, pytest.fail, sanitize, experiment_id=EXPERIMENT)
