"""Dedicated v3 experiment. Default dry-run. Paid runs require local, one-time approval."""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import os
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

from kvalue_v3.billing import TERMINAL
from kvalue_v3.completion import audit
from kvalue_v3.hidden import suite
from kvalue_v3.ledger import Ledger, LedgerError
from kvalue_v3.openrouter import BASE, MAXIMUM, NUSD, RATES, Router, config
from kvalue_v3.plan import plan, validate_plan
from kvalue_v3.runner import catalog, evaluate, public_files

from secure_autofix.llm import egress
from secure_autofix.sandbox import DockerSandbox

ROOT = Path(__file__).resolve().parents[1]
LIVE = Path("/var/lib/secure-autofix/kvalue-v3")
EXPERIMENT = "v3-model-v1"
IMAGE = "secure-autofix-sandbox:py312"


class Refused(RuntimeError):
    """Only static, non-sensitive diagnostics are displayed."""


def check(test, message):
    if not test:
        raise Refused(message)


def command(*args):
    return subprocess.check_output(args, cwd=ROOT, stderr=subprocess.DEVNULL, text=True).strip()


def identity(docker):
    sha = command("git", "rev-parse", "HEAD")
    validate_plan(plan())
    for bid in catalog():
        public_files(bid)
        suite(bid)
    if not docker:
        return sha, "synthetic"
    check(sys.platform == "linux" and DockerSandbox.available(), "Linux Docker required")
    dockerfile = (ROOT / "docker/v3.Dockerfile").read_text(encoding="utf-8")
    check(dockerfile.startswith("FROM " + BASE + "\n"), "Unexpected Docker base")
    image = command("docker", "image", "inspect", "--format", "{{.Id}}", IMAGE)
    check(re.fullmatch("sha256:[a-f0-9]{64}", image), "Local image not found")
    return sha, image


def approval_template(sha, image):
    # Construct metadata only. No file creation, credential access or HTTP client.
    meta = Ledger(LIVE / EXPERIMENT / "state.sqlite", new=True, synthetic=False,
                  config=config(), commit=sha, image=image, budget=1).meta
    del meta["budget_nusd"]
    return {**meta, "approved_usd": None, "slots": 84, "max_requests": 252,
            "max_request_nusd": MAXIMUM, "max_plan_nusd": 252 * MAXIMUM}


def approved_budget(document, template):
    amount = document.get("approved_usd")
    check(isinstance(amount, str) and re.fullmatch(r"(0|[1-9][0-9]{0,5})(\.[0-9]{1,9})?", amount),
          "Explicit positive decimal USD approval required")
    budget = int(Decimal(amount) * NUSD)
    check(budget > 0, "Approval is zero")
    expected = dict(template, approved_usd=amount)
    check(json.dumps(document, sort_keys=True) == json.dumps(expected, sort_keys=True),
          "Approval differs from this code, image, schedule or provider configuration")
    return budget


def authorize(mode, sha, image):
    # An approved, persistent single host is the sole authority for paid dispatch.
    check(not command("git", "status", "--porcelain"), "A clean checkout is required")
    check(not LIVE.is_symlink() and LIVE.is_dir() and LIVE.stat().st_uid == os.getuid()
          and not LIVE.stat().st_mode & 0o077, "Private persistent experiment directory required")
    root = LIVE / EXPERIMENT
    proof = LIVE / "approval.json" if mode == "new" else root / "approval.json"
    check(proof.is_file() and not proof.is_symlink(), "Missing local approval record")
    budget = approved_budget(json.loads(proof.read_text(encoding="utf-8")), approval_template(sha, image))
    if mode == "new":
        # Consume a single approval. Even loss of all SQLite files cannot recreate it.
        root.mkdir(mode=0o700, exist_ok=False)
        proof.rename(root / "approval.json")
        for path in (root, LIVE):
            fd = os.open(path, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    check(not root.is_symlink() and root.is_dir(), "Missing original experiment")
    return root / "state.sqlite", budget


def execute(ledger, *, limit, image, key=None):
    synthetic = ledger.meta["synthetic"]
    if synthetic:
        from kvalue_v3 import simulation
    else:
        check(key and image != "synthetic", "Live credentials and Docker required")
    for job in plan():
        if ledger.paused:
            break
        if not ledger.claim(job):
            continue
        sandbox = (simulation.sandbox(job) if synthetic and image == "synthetic"
                   else DockerSandbox(image=image, timeout_s=120))
        transport = simulation.transport(job) if synthetic else None
        client = Router(ledger, transport=transport, key=key)
        row, _ = evaluate(job, sandbox, client, rates=RATES, kind="synthetic" if synthetic else "model")
        ledger.finish(row)
        if ledger.paused:
            break
        if (client.stop and client.stop not in TERMINAL) or row["status"] == "infra_error":
            ledger.pause("preflight" if client.stop else "public_infra")
            break
        if limit == ledger.executed and job != ledger.jobs[-1]:
            ledger.pause()
            break


def export(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    with tmp.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(data, file, allow_nan=False, indent=2)
        file.write("\n")
        file.flush()
        os.fsync(file.fileno())
    tmp.replace(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("mode", nargs="?", default="dry-run",
                        choices=["dry-run", "new", "resume", "status"])
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--live", action="store_true", help="local approved experiment only")
    modes.add_argument("--simulate", action="store_true", help="isolated mock HTTP and virtual USD 1")
    parser.add_argument("--docker", action="store_true", help="inspect local image or grade mock responses in Docker")
    parser.add_argument("--state", type=Path, help="synthetic SQLite path")
    parser.add_argument("--out", type=Path, help="synthetic summary JSON path")
    parser.add_argument("--restore-sha256", help="expected SHA-256 on a new synthetic host")
    parser.add_argument("--limit", type=int, choices=range(1, 85), metavar="1..84")
    parser.add_argument("--acknowledge", metavar="SESSION", help="after manual billing review, skip this session")
    args = parser.parse_args(argv)
    if args.mode == "dry-run":
        check(not (args.live or args.simulate or args.state or args.out or args.limit or
                   args.restore_sha256 is not None or args.acknowledge is not None),
              "Use new or resume for execution")
        sha, image = identity(args.docker)
        if args.docker:
            info = approval_template(sha, image)
        else:
            info = {"mode": "dry-run", "config": config(), "commit": sha, "approved_usd": None,
                    "slots": 84, "max_requests": 252, "max_request_nusd": MAXIMUM,
                    "max_plan_nusd": 252 * MAXIMUM}
        print(json.dumps(info, indent=2))
        return 0

    check(args.live or args.simulate, "Select --simulate or explicitly approve --live")
    check(args.restore_sha256 is None or (args.simulate and args.mode == "resume"),
          "Import permitted only for synthetic resume")
    check(args.acknowledge is None or args.mode == "resume", "Review only applies to resume")
    if args.live:
        check(args.mode == "status" or egress.mode() != "local_only",
              "Local-only egress policy prohibits paid dispatch")
        check("GITHUB_ACTIONS" not in os.environ and "CI" not in os.environ
              and sys.platform == "linux" and not os.getenv("LLM_EXTRA_BODY")
              and args.state is None and args.out is None, "Live mode requires the original local Linux host")
        check(args.mode == "status" or sys.stdin.isatty(), "Interactive approval required")
    else:
        check(args.state and args.state.suffix == ".sqlite" and args.out and args.out.suffix == ".json",
              "Provide --state FILE.sqlite and --out FILE.json for simulation")
        check(not args.state.resolve().is_relative_to(LIVE.resolve())
              and not args.out.resolve().is_relative_to(LIVE.resolve()), "Reserved storage")
    sha, image = identity(args.live or args.docker)
    if args.live:
        path, budget = authorize(args.mode, sha, image)
        out = path.with_name("summary.json")
    else:
        path, budget, out = args.state, NUSD, args.out
    with Ledger(path, new=args.mode == "new", synthetic=args.simulate, config=config(),
                commit=sha, image=image, budget=budget, restore_sha256=args.restore_sha256,
                inspect=args.mode == "status") as ledger:
        if args.acknowledge is not None:
            current = ledger.summary()
            last = 83 - current["missing"]
            check(last >= 0 and args.acknowledge == ledger.jobs[last]["session_id"],
                  "Review must name the last claimed session")
            ledger.acknowledge()
        if args.mode != "status" and not ledger.paused and ledger.summary()["missing"]:
            key = None
            if args.live:
                key = getpass.getpass("OpenRouter key (local, hidden): ").strip()
                check(key and key.isascii() and key.isprintable(), "Invalid key")
            execute(ledger, limit=args.limit, image=image, key=key)
        summary = ledger.summary()
        summary["research"] = audit(summary)
        export(out, summary)
        export(out.with_suffix(".rows.json"), summary["rows"])
    print(json.dumps({k: summary[k] for k in (
        "experiment_id", "synthetic", "commit", "executed", "reused", "missing", "lost_sessions",
        "api_requests", "uncertain_requests", "spent_nusd", "held_nusd", "remaining_nusd",
        "pause_reason", "research"
    )}))
    return int(args.mode != "status" and summary["pause_reason"] not in (None, "manual"))


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        sys.exit(main())
    except Refused as exc:
        sys.exit(str(exc))
    except LedgerError:
        sys.exit("Checkpoint missing, unsafe, locked or incompatible. Inspect the original state.")
    except Exception:
        sys.exit("Experiment stopped. Check approval, Git, Docker and the original checkpoint.")
