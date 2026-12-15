"""Independent one-request compatibility check. Default mode prints an unsigned template."""

from __future__ import annotations

import getpass
import hashlib
import json
import logging
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import warnings
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

import httpx
from kvalue_v3.openrouter import MAXIMUM, MODEL, NUSD, PROVIDER, REASONS, Router, config
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from secure_autofix.llm import egress

ROOT = Path(__file__).resolve().parents[1]
LIVE = Path("/var/lib/secure-autofix/kvalue-v3-provider")
EXPERIMENT = "v3-provider-v1"
MESSAGE = "Reply with the word ready."
Count = Annotated[int, Field(ge=0)]
RESULT_REASONS = REASONS | {None, "incomplete_usage"}


class Refused(RuntimeError):
    """The caller must never print an exception containing a payload or credential."""


def require(condition):
    if not condition:
        raise Refused


def git(*args):
    return subprocess.check_output(("git", *args), cwd=ROOT, text=True,
                                   stderr=subprocess.DEVNULL).strip()


def canonical(value):
    return json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":"))


def template(sha):
    require(re.fullmatch("[a-f0-9]{40}", sha))
    return {"experiment_id": EXPERIMENT, "synthetic": False, "commit": sha,
            "config": config(), "max_requests": 1, "max_request_nusd": MAXIMUM,
            "approved_usd": None, "key_limit_usd": None, "key_limit_confirmed": None}


def approved_limits(proof, sha):
    """The operator attests to the dedicated key's cap. No key-management API is queried."""
    require(isinstance(proof, dict))
    expected = template(sha)
    limits = []
    for name in ("approved_usd", "key_limit_usd"):
        amount = proof.get(name)
        require(isinstance(amount, str) and re.fullmatch(r"(0|[1-9][0-9]{0,5})(\.[0-9]{1,9})?", amount))
        expected[name] = amount
        limits.append(int(Decimal(amount) * NUSD))
    expected["key_limit_confirmed"] = True
    require(canonical(proof) == canonical(expected) and MAXIMUM <= limits[1] <= limits[0])
    return tuple(limits)


def private(path, *, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    require(kind and path.resolve() == path and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == (0o700 if directory else 0o600))


def sync(directory):
    if os.name == "posix":
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


class Metadata(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, hide_input_in_errors=True)


class Reservation(Metadata):
    experiment_id: Literal["v3-provider-v1"]
    synthetic: bool
    commit: Annotated[str, Field(pattern="^[0-9a-f]{40}$")]
    config_hash: Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
    budget_nusd: Count
    key_limit_nusd: Count | None
    maximum_nusd: Count


class Settlement(Metadata):
    actual_nusd: Count | None
    billing_uncertain: bool
    provider_ok: bool | None
    response_seconds: Annotated[float, Field(ge=0)]


class Result(Metadata):
    model_ok: bool | None
    finish_reason: Literal["stop", "length", "content_filter", "error", "tool_calls",
                           "null", "missing", "unknown"] | None
    prompt_tokens: Count | None
    completion_tokens: Count | None
    reasoning_tokens: Count | None
    actual_cost: Annotated[float, Field(ge=0)] | None
    compatible: bool
    reason: str | None


def write_once(path, record):
    # The permanent directory blocks another invocation even if this write is interrupted.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write(record.model_dump_json() + "\n")
        file.flush()
        os.fsync(file.fileno())
    sync(path.parent)


def status(directory):
    """Read only closed metadata. Missing final records never authorize a retry."""
    summary = {"kind": "provider_check", "experiment_id": EXPERIMENT, "status": "interrupted",
               "api_requests": None, "review_required": True}
    for name, schema in (("reservation", Reservation), ("settlement", Settlement), ("result", Result)):
        path = directory / f"{name}.json"
        if not path.is_file() or path.is_symlink():
            return summary
        try:
            data = schema.model_validate_json(path.read_bytes()).model_dump()
        except (OSError, ValidationError):
            return summary  # Interrupted write. Preserve earlier durable evidence and holds.
        if name == "reservation":
            summary.update(actual_nusd=None, billing_uncertain=True, spent_nusd=0,
                           held_nusd=data["maximum_nusd"],
                           remaining_nusd=data["budget_nusd"] - data["maximum_nusd"])
        if name == "settlement":
            spent = data["actual_nusd"] or 0
            held = max(0, summary["maximum_nusd"] - spent) if data["billing_uncertain"] else 0
            summary.update(api_requests=1, spent_nusd=spent, held_nusd=held,
                           remaining_nusd=summary["budget_nusd"] - spent - held)
        if name == "result":
            require(data["reason"] in RESULT_REASONS)
            summary.update(status="completed", review_required=not data["compatible"])
        summary.update(data)
    return summary


class Journal:
    """Claim the entire one-shot check. No resume, second attempt or benchmark slots."""

    def __init__(self, directory, sha, *, synthetic, budget, key_limit=None):
        require(MAXIMUM <= budget and (synthetic or MAXIMUM <= key_limit <= budget))
        self.meta = {"synthetic": synthetic, "config": config()}
        self.directory = directory
        self.reservation = Reservation(
            experiment_id=EXPERIMENT, synthetic=synthetic, commit=sha,
            config_hash=hashlib.sha256(canonical(config()).encode()).hexdigest(),
            budget_nusd=budget, key_limit_nusd=key_limit, maximum_nusd=MAXIMUM,
        )
        self.settlement = None
        self.started = None
        directory.mkdir(mode=0o700, exist_ok=False)
        sync(directory.parent)

    def reserve(self, maximum):
        require(self.started is None and maximum == self.reservation.maximum_nusd)
        if not self.reservation.synthetic:
            proof = self.directory / "approval.json"
            require(self.directory == LIVE / EXPERIMENT)
            private(proof)
            require(approved_limits(json.loads(proof.read_bytes()), self.reservation.commit)
                    == (self.reservation.budget_nusd, self.reservation.key_limit_nusd))
        write_once(self.directory / "reservation.json", self.reservation)
        self.started = time.perf_counter()

    def settle(self, actual, *, uncertain, reason, provider_ok, **kwargs):
        require(self.started is not None and self.settlement is None)
        item = Settlement(actual_nusd=actual, billing_uncertain=uncertain, provider_ok=provider_ok,
                          response_seconds=round(time.perf_counter() - self.started, 6))
        write_once(self.directory / "settlement.json", item)
        self.settlement = item


def check_once(journal, *, transport=None, key=None):
    require(journal.started is None and journal.reservation.synthetic is journal.meta["synthetic"])
    client = Router(journal, transport=transport, key=key)
    try:
        valid = bool(client.complete([{"role": "user", "content": MESSAGE}]).strip())
    except RuntimeError:
        valid = False
    bill = journal.settlement
    require(bill is not None)
    info = client.last_usage if isinstance(client.last_usage, dict) else {}
    details = info.get("completion_tokens_details")

    def count(value):
        return value if type(value) is int and value >= 0 else None

    prompt, output = count(info.get("prompt_tokens")), count(info.get("completion_tokens"))
    raw_reasoning = details.get("reasoning_tokens") if isinstance(details, dict) else None
    if raw_reasoning is None:
        raw_reasoning = info.get("reasoning_tokens")
    reasoning = count(raw_reasoning)
    reason = client.stop
    if reason is None and not (valid and client.last_model_ok and bill.provider_ok
                               and client.last_provider == PROVIDER and client.last_finish == "stop"):
        reason = "invalid_response"
    if reason is None and (bill.billing_uncertain or bill.actual_nusd is None or None in (prompt, output)
                           or (raw_reasoning is not None and reasoning is None)
                           or (reasoning is not None and reasoning > output)):
        reason = "incomplete_usage"
    require(reason in RESULT_REASONS)
    record = Result(model_ok=client.last_model_ok, finish_reason=client.last_finish,
                    prompt_tokens=prompt, completion_tokens=output, reasoning_tokens=reasoning,
                    actual_cost=float(info["cost"]) if bill.actual_nusd is not None else None,
                    compatible=reason is None, reason=reason)
    write_once(journal.directory / "result.json", record)
    return status(journal.directory)


def mock_reply(request):
    return httpx.Response(200, json={
        "model": MODEL, "provider": PROVIDER,
        "choices": [{"message": {"role": "assistant", "content": "ready"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 2, "cost": 0.0000022,
                  "completion_tokens_details": {"reasoning_tokens": 0}},
    })


def live(sha):
    require(sys.platform == "linux" and sys.stdin.isatty() and "GITHUB_ACTIONS" not in os.environ
            and "CI" not in os.environ and not os.getenv("LLM_EXTRA_BODY")
            and egress.mode() == "allowlist" and not git("status", "--porcelain"))
    private(LIVE, directory=True)
    proof, directory = LIVE / "approval.json", LIVE / EXPERIMENT
    require(not directory.exists())
    private(proof)
    original = proof.read_bytes()
    budget, limit = approved_limits(json.loads(original), sha)
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        key = getpass.getpass("Dedicated capped OpenRouter key (hidden): ").strip()
    require(key and key.isascii() and key.isprintable() and sha == git("rev-parse", "HEAD")
            and not git("status", "--porcelain"))
    journal = Journal(directory, sha, synthetic=False, budget=budget, key_limit=limit)
    consumed = proof.rename(directory / "approval.json")
    sync(directory)
    sync(LIVE)
    private(consumed)
    require(consumed.read_bytes() == original)
    return check_once(journal, key=key)


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    require(len(args) <= 1)
    mode = args[0] if args else "--dry-run"
    require(mode in ("--dry-run", "--simulate", "--live", "--status"))
    if mode == "--status":
        require(sys.platform == "linux")
        private(LIVE, directory=True)
        private(LIVE / EXPERIMENT, directory=True)
        report = status(LIVE / EXPERIMENT)
    else:
        sha = git("rev-parse", "HEAD")
        if mode == "--dry-run":
            report = template(sha)
        elif mode == "--simulate":
            with tempfile.TemporaryDirectory() as tmp:
                journal = Journal(Path(tmp) / EXPERIMENT, sha, synthetic=True, budget=NUSD)
                report = check_once(journal, transport=httpx.MockTransport(mock_reply))
        else:
            report = live(sha)
    print(json.dumps(report, indent=2, allow_nan=False))
    return int(mode in ("--simulate", "--live") and not report["compatible"])


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        sys.exit(main())
    except (Exception, KeyboardInterrupt):
        sys.exit("Provider check refused or interrupted. Check approval and --status. Never resend.")
