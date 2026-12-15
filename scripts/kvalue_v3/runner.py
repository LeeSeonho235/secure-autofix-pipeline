"""Public repair, then isolated grading. No model construction or persistence of free text."""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from xml.etree import ElementTree as ET

from build_kvalue_v3 import SUITE, TARGET, TEST, TEST_CMD, digest
from validate_kvalue_v3 import check_files, require, verify_index

from secure_autofix.agent import RepairAgent
from secure_autofix.agent.collector import RepairContext
from secure_autofix.agent.prompts import SYSTEM_PROMPT, build_user_prompt
from secure_autofix.agent.verify import parse_junit, split_canary
from secure_autofix.masking import TokenVault

from .billing import TERMINAL
from .hidden import grade
from .openrouter import MODEL, RATES, Router, pinned
from .records import Row, checked, cost, exposure, request_counts, successes, totals
from .telemetry import CountedGateway, PreDispatchStop, RejectedResponse, UncertainDispatch


def catalog():
    manifest = (SUITE / "manifest.json").read_text(encoding="utf-8")
    sources = (SUITE / "sources.json").read_text(encoding="utf-8")
    require(digest(manifest.encode()) == "b989fed489b464f4abdb2b2628e5675b477f522785e47b0dccb7b0d9a8c10d4e"
            and digest(sources.encode()) == "064cc9ab3b6d2f16953b4c636d917525cea862d4b7b63bc829a688f9a230cc66",
            "Changed v3 inputs")
    bugs = json.loads(manifest)["bugs"]
    selected = verify_index(json.loads(sources)["candidates"], bugs)
    return {r["bug_id"]: (r, b) for r, b in zip(selected, bugs, strict=True)}


def public_files(bid):
    record, bug = catalog()[bid]
    files = check_files(SUITE, bug, record)
    return record, {name: files[f"{bid}/{name}"] for name in (TARGET, TEST)}


def make_row(job, gateway, *, status, kind, attempts=0, verification="not_run",
             seconds=None, hidden="not_run", rates=None):
    first, final = successes(status, attempts, verification)
    preview = kind == "dry_run"
    tokens = totals(gateway.requests)
    providers = gateway.llm.providers
    provider = next(iter(providers)) if kind == "model" and len(providers) == 1 else None
    experiment_id, model = {
        "dry_run": ("v3-dry-v1", "offline"),
        "synthetic": ("v3-synthetic-v1", "synthetic"),
        "model": ("v3-model-v1", MODEL),
    }[kind]
    public = "passed" if final else "unverified" if status == "infra_error" else "failed"
    row = Row(
        experiment_id=experiment_id, model=model, provider=provider, kind=kind, synthetic=kind != "model",
        bug_id=job["bug_id"], condition=job["condition"], repetition=job["repetition"],
        status=status, verification_status=verification,
        public_test_result="not_run" if preview else public, hidden_test_result=hidden,
        first_attempt_success=None if preview else first, final_success=None if preview else final,
        hidden_test_success={"passed": True, "failed": False}.get(hidden),
        public_pass_hidden_fail=None if preview else final and hidden == "failed",
        repair_attempts=attempts, execution_time=seconds, token_usage=tokens,
        cost=cost(tokens, rates, gateway.requests),
        exposure_metrics=exposure(gateway.requests), masking_metrics=gateway.counts(),
        requests=gateway.requests, **request_counts(gateway.requests),
    )
    return checked(row.model_dump())


def preview(job):
    """One local gateway preview per slot. No tests, repairs or client in this path."""
    record, files = public_files(job["bug_id"])
    gateway = CountedGateway(record, job["condition"])
    ctx = RepairContext("Offline preview", files=files, tree=list(files))
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": build_user_prompt(ctx, TEST_CMD)}]
    try:
        gateway.chat(messages, vault=TokenVault(), session_id=job["session_id"])
        status = "dry_run"
    except PermissionError:
        status = "blocked"
    return make_row(job, gateway, status=status, kind="dry_run")


class PublicChecks:
    """Reject an invalid baseline before a request, including JUnit fallback."""

    def __init__(self, sandbox, record):
        self.sandbox = sandbox
        self.timeout_s = sandbox.timeout_s
        self.expected = {f"tests.test_cases::test_case_{i}": "failed" if c["regression"] else "passed"
                         for i, c in enumerate(record["cases"], 1)}
        self.started = False
        self.unavailable = False

    def complete(self, result):
        xml = result.reports.get("junit.xml")
        return (not result.timed_out and result.exit_code == 1
                and len(list(ET.fromstring(xml).iter("testcase"))) == len(self.expected) + 1)

    def run(self, workdir, command, canary=None):
        result = self.sandbox.run(workdir, command, canary=canary)
        report = parse_junit(result.reports.get("junit.xml"))
        if not self.started:
            before, marker = split_canary(report, canary)
            require(before and before.results == self.expected and marker == "failed"
                    and self.complete(result), "Invalid baseline")
            self.started = True
        elif result.timed_out or report is None:
            # Let RepairAgent clean up its candidate before blocking any further dispatch.
            self.unavailable = True
        return result


def evaluate(job, sandbox, client, *, kind="synthetic", rates=None):
    """Use an injected client. The command-line verification only supplies synthetic controls."""
    require(kind in ("synthetic", "model") and client is not None and job["max_attempts"] == 3,
            "Invalid evaluation configuration")
    if kind == "model" or isinstance(client, Router):
        require(sandbox.timeout_s == 120 and pinned(client) and job["model"] == MODEL
                and client.synthetic == (kind == "synthetic") and rates == RATES,
                "Model configuration mismatch")
    bid = job["bug_id"]
    record, files = public_files(bid)
    checks = PublicChecks(sandbox, record)
    gateway = CountedGateway(record, job["condition"], client, public_checks=checks)
    agent = RepairAgent(gateway, checks, TEST_CMD, max_attempts=job["max_attempts"])
    start = time.monotonic()
    status, verification, hidden = "infra_error", "not_run", "not_run"
    attempts = 0
    counts = None
    try:
        with tempfile.TemporaryDirectory() as td:
            for name, data in files.items():
                path = Path(td) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(data, encoding="utf-8")
            result = agent.run(Path(td))
            seconds = time.monotonic() - start
        attempts = len(result.attempts)
        verification = result.verification_mode
        status = result.status
        if kind == "model" and gateway.llm.providers:
            require(len(gateway.llm.providers) == 1 and None not in gateway.llm.providers,
                    "Unavailable or inconsistent provider")
        # Also handle replayed or legacy traces that continued after a transport error.
        if (any(r.outcome == "call_error" for r in gateway.requests)
                or any(a.sandbox and (a.sandbox.timed_out or not a.verdict.report)
                       for a in result.attempts)):
            status = "infra_error"
        elif status == "fixed":
            require(set(result.changes) == {TARGET} and verification == "structured"
                    and checks.complete(result.final.sandbox)
                    and result.final.verdict.report.results == dict.fromkeys(checks.expected, "passed"),
                    "Invalid public patch")
        elif status not in ("failed", "blocked"):
            status = "infra_error"
    except (UncertainDispatch, PreDispatchStop, RejectedResponse):
        attempts = len(gateway.requests)
        status = TERMINAL.get(gateway.requests[-1].outcome, "infra_error") if attempts else "infra_error"
        verification = "structured" if checks.started else "not_run"
        seconds = time.monotonic() - start
    except Exception:
        status, attempts = "infra_error", len(gateway.requests)
        seconds = time.monotonic() - start
    # The repair loop and its workspace have ended. This branch cannot trigger another call.
    if status == "fixed":
        try:
            counts = grade(bid, result.changes[TARGET][1], sandbox)
            hidden = "failed" if counts["failed"] else "passed"
        except Exception:
            hidden = "infra_error"
    return make_row(job, gateway, status=status, kind=kind, attempts=attempts,
                    verification=verification, seconds=round(seconds, 6), hidden=hidden,
                    rates=rates), counts
