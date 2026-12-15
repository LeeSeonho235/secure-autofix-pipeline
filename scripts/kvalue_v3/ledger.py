"""Host-local, single-writer checkpoint for the v3 model experiment.

The database and its independent digest must both be current before dispatch.
No database write can be atomic with the external request. A claimed slot is
therefore never dispatched again, even after explicit review of an interruption.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path

from .plan import _fingerprint, plan
from .records import checked

_REASONS = {
    "uncertain", "timeout", "http_429", "http_500", "http_error", "empty",
    "missing_cost", "provider_mismatch", "model_mismatch", "token_limit",
    "overcharge", "invalid_response", "transport",
}
_RESUMABLE = {"manual", "preflight", "public_infra"}


class LedgerError(RuntimeError):
    """The current checkpoint cannot authorize the requested operation."""


class BudgetExceeded(LedgerError):
    """Reservation denied before sending anything to the provider."""


def _require(ok):
    if not ok:
        raise LedgerError("Unsafe checkpoint or invalid ledger operation")


def _amount(value):
    _require(type(value) is int and 0 <= value < 2**63)
    return value


def _json(value):
    return json.dumps(value, sort_keys=True, allow_nan=False)


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _connect(path, mode="rw"):
    return sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=0)


class Ledger:
    """One context per invocation. All monetary amounts are integer nano-USD.

    Keep the .lock sentinel and .sha256 anchor on the durable host, including
    between runs. Only synthetic checkpoints can be imported on an empty host.
    A runner receiving a checkpoint must obtain its digest independently.
    """

    def __init__(self, path: Path, *, new: bool, synthetic: bool, config: dict,
                 commit: str, image: str, budget: int, restore_sha256: str | None = None,
                 inspect: bool = False):
        _require(all(type(v) is bool for v in (new, synthetic, inspect)))
        _require(not (inspect and new) and isinstance(config, dict) and config)
        _require(restore_sha256 is None or (synthetic and not new and not inspect))
        _require((synthetic and commit == "synthetic") or re.fullmatch("[a-f0-9]{40}", commit))
        _require((synthetic and image == "synthetic") or re.fullmatch("sha256:[a-f0-9]{64}", image))
        _require(_amount(budget) > 0 and not path.is_symlink())
        self.path = path.resolve()
        self.lock = Path(str(self.path) + ".lock")
        self.anchor = Path(str(self.path) + ".sha256")
        self.new, self.restore, self.inspect = new, restore_sha256, inspect
        self.jobs = plan()
        experiment = "v3-synthetic-v1" if synthetic else "v3-model-v1"
        self.meta = {
            "experiment_id": experiment, "synthetic": synthetic,
            "plan_hash": _fingerprint(self.jobs, experiment),
            # Caller supplies only the fixed public model, rates and image policy.
            "config": json.loads(_json(config)),
            "config_hash": hashlib.sha256(_json(config).encode()).hexdigest(),
            "commit": commit, "image": image, "budget_nusd": budget,
        }
        self._stack = ExitStack()
        self.job = None
        self.executed = 0

    def __enter__(self):
        try:
            self._open()
            return self
        except (sqlite3.Error, OSError, ValueError):
            self._stack.close()
            raise LedgerError("Checkpoint unavailable, busy or invalid") from None
        except BaseException:
            self._stack.close()
            raise

    def __exit__(self, *_):
        self._stack.close()

    def _open(self):
        if self.new:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            _require(not self.path.exists())
        else:
            _require(self.path.is_file())
        _require(not self.lock.is_symlink() and not self.anchor.is_symlink())
        if self.new or self.restore is not None:
            _require(not self.anchor.exists())
            if self.restore is not None:
                _require(_sha(self.path) == self.restore)
            self.lock.touch(mode=0o600, exist_ok=False)
        # This independent SQLite lock spans all commits, network calls and
        # grading, including on Windows. Process death releases the lock.
        self._lock_stat = self.lock.stat()
        guard = self._stack.enter_context(closing(_connect(self.lock)))
        guard.execute("BEGIN EXCLUSIVE")
        if self.new:
            self.path.touch(mode=0o600, exist_ok=False)
        self._db_stat = self.path.stat()
        if not self.new and self.restore is None:
            self._verify()
        self.db = self._stack.enter_context(closing(_connect(
            self.path, "ro" if self.inspect else "rw")))
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA synchronous = FULL")
        self.db.execute("PRAGMA foreign_keys = ON")
        _require(self.db.execute("PRAGMA journal_mode").fetchone()[0] == "delete")
        if self.new:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                self.db.execute("CREATE TABLE experiment(identity TEXT, pause TEXT)")
                self.db.execute("INSERT INTO experiment VALUES (?, NULL)", (_json(self.meta),))
                self.db.execute("""CREATE TABLE runs(
                    session TEXT PRIMARY KEY, payload TEXT, acknowledged INTEGER DEFAULT 0)""")
                self.db.execute("""CREATE TABLE requests(
                    session TEXT REFERENCES runs(session), attempt INTEGER,
                    maximum_nusd INTEGER, actual_nusd INTEGER, state TEXT, reason TEXT,
                    provider_ok INTEGER, PRIMARY KEY(session,attempt))""")
        _require(self.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok")
        identities = self.db.execute("SELECT identity FROM experiment").fetchall()
        _require(len(identities) == 1 and identities[0][0] == _json(self.meta))
        self.summary()  # Check stored identities, sequence and closed result schema.
        if self.new or self.restore is not None:
            self._seal()
        if self._reason() in _RESUMABLE and not self.inspect:
            with self._write():
                self.db.execute("UPDATE experiment SET pause=NULL")

    def _verify(self):
        try:
            _require(os.path.samestat(self._lock_stat, self.lock.stat()))
            _require(os.path.samestat(self._db_stat, self.path.stat()))
            _require(self.anchor.read_text(encoding="ascii") == _sha(self.path))
        except OSError:
            raise LedgerError("Checkpoint no longer available") from None

    def _seal(self):
        # A failure between SQLite commit and digest replacement is a hard
        # stop. Never “repair” an old digest from an untrusted checkpoint.
        temp = Path(str(self.anchor) + ".tmp")
        with temp.open("x", encoding="ascii") as f:
            f.write(_sha(self.path))
            f.flush()
            os.fsync(f.fileno())
        temp.replace(self.anchor)
        if os.name == "posix":
            directory = os.open(self.path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)

    @contextmanager
    def _write(self):
        _require(not self.inspect)
        self._verify()
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield
        self._seal()

    def _reason(self):
        pause = self.db.execute("SELECT pause FROM experiment").fetchone()[0]
        return None if pause == "interrupted" and self.job is not None else pause

    @property
    def paused(self):
        return self._reason() is not None

    def pause(self, reason="manual"):
        _require(self.job is None and not self.paused and reason in _RESUMABLE)
        with self._write():
            self.db.execute("UPDATE experiment SET pause=?", (reason,))

    def acknowledge(self):
        """Resume *after* review. No refund, reservation release or replay."""
        _require(self.job is None and self._reason() in (_REASONS - {"overcharge"}) | {"interrupted"})
        with self._write():
            self.db.execute("""UPDATE requests SET state='uncertain', reason='interrupted'
                               WHERE state='reserved'""")
            self.db.execute("UPDATE runs SET acknowledged=1 WHERE rowid=(SELECT MAX(rowid) FROM runs)")
            self.db.execute("UPDATE experiment SET pause=NULL")

    def claim(self, job) -> bool:
        _require(self.job is None and not self.paused and job in self.jobs)
        if self.db.execute("SELECT 1 FROM runs WHERE session=?", (job["session_id"],)).fetchone():
            return False
        index = self.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
        _require(_json(self.jobs[index]) == _json(job))
        with self._write():
            self.db.execute("INSERT INTO runs(session) VALUES (?)", (job["session_id"],))
            # Remains set until the final result is durable, even on SIGKILL.
            self.db.execute("UPDATE experiment SET pause='interrupted'")
        self.job = job.copy()
        return True

    def _balance(self):
        spent = held = 0
        for amount, maximum, state in self.db.execute(
                "SELECT actual_nusd, maximum_nusd, state FROM requests"):
            spent += amount or 0
            if state != "settled":
                held += max(0, maximum - (amount or 0))
        return spent, held, self.meta["budget_nusd"] - spent - held

    def reserve(self, maximum: int) -> int:
        _require(self.job and not self.paused and _amount(maximum) > 0)
        session = self.job["session_id"]
        history = self.db.execute("SELECT state FROM requests WHERE session=?", (session,)).fetchall()
        _require(len(history) < self.job["max_attempts"] and all(r[0] == "settled" for r in history))
        if maximum > self._balance()[2]:
            with self._write():
                self.db.execute("UPDATE experiment SET pause='budget'")
            raise BudgetExceeded("Insufficient unreserved budget")
        attempt = len(history) + 1
        with self._write():
            self.db.execute("""INSERT INTO requests(session,attempt,maximum_nusd,state)
                               VALUES (?,?,?,'reserved')""", (session, attempt, maximum))
        return attempt

    def settle(self, actual: int | None, *, uncertain=False, reason="uncertain",
               provider_ok: bool | None = None):
        _require(self.job and not self.paused and reason in _REASONS)
        _require(type(uncertain) is bool and (provider_ok is None or type(provider_ok) is bool))
        session = self.job["session_id"]
        entry = self.db.execute("""SELECT maximum_nusd FROM requests
                                   WHERE session=? AND state='reserved'""", (session,)).fetchone()
        _require(entry is not None)
        if actual is not None and _amount(actual) > entry[0]:
            uncertain, reason = True, "overcharge"
        elif not uncertain and (provider_ok is False or (not self.meta["synthetic"] and not provider_ok)):
            uncertain, reason = True, "provider_mismatch"
        elif actual is None and not uncertain:
            uncertain, reason = True, "missing_cost"
        with self._write():
            self.db.execute("""UPDATE requests SET actual_nusd=?,state=?,reason=?,provider_ok=?
                               WHERE session=? AND state='reserved'""",
                            (actual, "uncertain" if uncertain else "settled",
                             reason if uncertain else None, provider_ok, session))
            if uncertain:
                self.db.execute("UPDATE experiment SET pause=?", (reason,))

    def _row(self, job, data):
        row = checked(data)
        _require(row["experiment_id"] == self.meta["experiment_id"])
        _require(all(row[k] == job[k] for k in ("bug_id", "condition", "repetition")))
        states = self.db.execute("SELECT state FROM requests WHERE session=?",
                                 (job["session_id"],)).fetchall()
        _require(row["api_requests"] == len(states) and all(s[0] != "reserved" for s in states))
        _require(row["uncertain_requests"] == sum(s[0] == "uncertain" for s in states))
        return row

    def finish(self, row):
        _require(self.job is not None)
        safe = self._row(self.job, row)
        with self._write():
            self.db.execute("UPDATE runs SET payload=? WHERE session=?",
                            (_json(safe), self.job["session_id"]))
            self.db.execute("UPDATE experiment SET pause=NULL WHERE pause='interrupted'")
        self.job = None
        self.executed += 1

    def summary(self):
        rows, lost, acknowledged = [], [], []
        slots = self.db.execute("SELECT * FROM runs ORDER BY rowid").fetchall()
        _require(len(slots) <= len(self.jobs))
        for i, slot in enumerate(slots):
            job = self.jobs[i]
            _require(job["session_id"] == slot["session"])
            if slot["payload"] is None:
                lost.append(slot["session"])
            else:
                rows.append(self._row(job, json.loads(slot["payload"])))
            if slot["acknowledged"]:
                acknowledged.append(slot["session"])
        requests = [dict(r) for r in self.db.execute("SELECT * FROM requests ORDER BY rowid")]
        for r in requests:
            if r["provider_ok"] is not None:
                r["provider_ok"] = bool(r["provider_ok"])
        spent, held, remaining = self._balance()
        errors = sum(r["status"] == "infra_error" for r in rows)
        return {
            **self.meta, "rows": rows, "requests": requests,
            "executed": self.executed, "reused": len(rows) - self.executed,
            "completed": len(rows) - errors, "infra_errors": errors,
            "missing": len(self.jobs) - len(slots), "lost_sessions": lost,
            "acknowledged_sessions": acknowledged, "api_requests": len(requests),
            "uncertain_requests": sum(r["state"] != "settled" for r in requests),
            "spent_nusd": spent, "held_nusd": held, "remaining_nusd": remaining,
            "paused": self.paused, "pause_reason": self._reason(),
        }
