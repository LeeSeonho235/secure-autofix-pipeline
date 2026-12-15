"""Frozen v3 schedule and durable claims. This module never constructs a model."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

_MANIFEST = Path(__file__).resolve().parents[2] / "benchmarks/repair/kvalue_v3/manifest.json"
_CONDITIONS = ("C0", "C2", "C2v", "C6")
_STATUSES = ("infra_error", "dry_run", "blocked", "fixed", "failed")


def plan() -> list[dict]:
    """Manifest order, rotating the first condition once per repetition."""
    ids = [b["path"] for b in json.loads(_MANIFEST.read_text(encoding="utf-8"))["bugs"]]
    if len(ids) != 7 or len(set(ids)) != 7:
        raise ValueError("Expected seven distinct v3 bugs")
    return [
        {
            "bug_id": bid,
            "condition": condition,
            "repetition": offset + 1,
            "max_attempts": 3,
            "session_id": f"{bid}-{condition}-{offset + 1}",
            "model": "anthropic/claude-haiku-5.5",
        }
        for bid in ids
        for offset in range(3)
        for condition in _CONDITIONS[offset:] + _CONDITIONS[:offset]
    ]


def validate_plan(jobs: list[dict]) -> None:
    if (
        not isinstance(jobs, list)
        or jobs != plan()
        or any(type(j["repetition"]) is not int or type(j["max_attempts"]) is not int for j in jobs)
    ):
        raise ValueError("Expected exactly the 84 preregistered jobs in order")


def _fingerprint(jobs: list[dict], experiment_id: str) -> str:
    validate_plan(jobs)
    if not re.fullmatch("[a-z0-9-]+", experiment_id):
        raise ValueError("Invalid experiment ID")
    return hashlib.sha256(json.dumps([experiment_id, jobs], sort_keys=True).encode()).hexdigest()


def _checked(row, job, experiment_id, validate):
    expected = {k: job[k] for k in ("bug_id", "condition", "repetition")}
    expected["experiment_id"] = experiment_id

    def matches(candidate):
        return (
            isinstance(candidate, dict)
            and all(candidate.get(k) == v for k, v in expected.items())
            and type(candidate["repetition"]) is int
            and candidate.get("status") in _STATUSES
        )

    try:
        if matches(row):
            safe = validate(row)
            if matches(safe):
                return safe
    except Exception:
        pass  # Even schema validation errors can contain rejected input.
    raise ValueError("Invalid experiment result")


def _read(db, jobs, experiment_id, signature, validate):
    if db.execute("SELECT fingerprint FROM experiment").fetchall() != [(signature,)]:
        raise ValueError("Experiment or plan mismatch")
    lookup = {j["session_id"]: j for j in jobs}
    records = {}
    for session, raw in db.execute("SELECT session, payload FROM runs"):
        if session not in lookup:
            raise ValueError("Unexpected session")
        records[session] = (
            None
            if raw is None
            else _checked(json.loads(raw), lookup[session], experiment_id, validate)
        )
    return records


def _summary(jobs, records, executed=0):
    rows = [records[j["session_id"]] for j in jobs if records.get(j["session_id"]) is not None]
    errors = sum(r["status"] == "infra_error" for r in rows)
    return {
        "rows": rows,
        "missing": len(jobs) - len(records),
        "uncertain": len(records) - len(rows),
        "missing_sessions": [j["session_id"] for j in jobs if j["session_id"] not in records],
        "uncertain_sessions": [key for key, payload in records.items() if payload is None],
        "completed": len(rows) - errors,
        "infra_errors": errors,
        "hidden_infra_errors": sum(r.get("hidden_test_result") == "infra_error" for r in rows),
        "executed": executed,
        "reused": len(rows) - executed,
    }


def inspect_progress(
    path: Path, jobs: list[dict], validate: Callable, *, experiment_id: str
) -> dict:
    """Read a checkpoint without creating a file or claiming any jobs."""
    signature = _fingerprint(jobs, experiment_id)
    if not path.exists():
        return _summary(jobs, {})
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return _summary(jobs, _read(db, jobs, experiment_id, signature, validate))


def resume(
    path: Path, jobs: list[dict], execute: Callable, validate: Callable, *, experiment_id: str
) -> dict:
    """Commit a claim before dispatch. An interrupted claim stays uncertain indefinitely.

    An external call cannot share a transaction with SQLite. Never redispatch a
    claimed job automatically, even if its response or local write was lost.
    """
    signature = _fingerprint(jobs, experiment_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA synchronous = FULL")
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS experiment (id INTEGER PRIMARY KEY, fingerprint TEXT)"
            )
            db.execute("INSERT OR IGNORE INTO experiment VALUES (1, ?)", (signature,))
            db.execute("CREATE TABLE IF NOT EXISTS runs (session TEXT PRIMARY KEY, payload TEXT)")
            known = _read(db, jobs, experiment_id, signature, validate)
        executed = 0
        for job in jobs:
            session = job["session_id"]
            if session in known:
                continue
            with db:
                claim = db.execute("INSERT OR IGNORE INTO runs VALUES (?, NULL)", (session,))
            if not claim.rowcount:  # Another worker claimed it after the snapshot.
                continue
            try:
                row = execute(job.copy())
            except Exception:
                raise RuntimeError("Interrupted job left uncertain") from None
            safe = _checked(row, job, experiment_id, validate)
            payload = json.dumps(safe, sort_keys=True, allow_nan=False)
            with db:
                db.execute("UPDATE runs SET payload = ? WHERE session = ?", (payload, session))
            executed += 1
        return _summary(jobs, _read(db, jobs, experiment_id, signature, validate), executed)
