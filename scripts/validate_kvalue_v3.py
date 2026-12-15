"""Validate v3 locally without model access. Use --oracle for reviewed code in isolation."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import eval_repair as evaluation
from build_kvalue_v3 import SUITE, TARGET, TEST, TEST_CMD, load_sources, manifest_entry, test_source

from secure_autofix.agent import RepairAgent
from secure_autofix.llm import ScriptedLLM
from secure_autofix.masking import Masker, TokenVault
from secure_autofix.masking.legend import describe_shape
from secure_autofix.masking.masker import TOKEN_RE
from secure_autofix.sandbox import SandboxResult, build_sandbox
from secure_autofix.sandbox.runner import write_canary

MODES = {"C0": "none", "C2": "token", "C2v": "token_var", "C6": "legend_shape"}


def require(ok, detail: str) -> None:
    if not ok:
        raise ValueError(detail)


def verify_index(records: list[dict], bugs: list[dict]) -> list[dict]:
    selected = []
    ids, commits = set(), set()
    for r in records:
        bid = r["bug_id"]
        key = (r["repository"], r["fixed_commit"])
        require(re.fullmatch("[a-z][a-z0-9_]+", bid) and bid not in ids, f"Invalid id: {bid}")
        require(key not in commits and r["buggy_commit"] != key[1], f"Duplicate commit: {bid}")
        ids.add(bid)
        commits.add(key)
        for field in ("buggy_commit", "fixed_commit"):
            require(re.fullmatch("[0-9a-f]{40}", r[field]), f"Invalid pin: {bid}")
        require(r["source_url"] == f"https://github.com/{key[0]}/commit/{key[1]}", bid)
        require(r["decision"] in {"selected", "deferred", "excluded"}, bid)
        keep = r["decision"] == "selected"
        require(bool(r["selection_reason"]) == keep and bool(r["exclusion_reason"]) != keep, bid)
        if keep:
            selected.append(r)
    require(selected and [r["bug_id"] for r in selected] == [b["path"] for b in bugs],
            "Manifest does not match selected sources")
    return selected


def check_files(base: Path, bug: dict, record: dict) -> dict[str, str]:
    bid = record["bug_id"]
    paths = {f"{bid}/{name}" for name in [TARGET, TEST, "LICENSE"]}
    for item in record.get("additional_notices", []):
        require(re.fullmatch(r"LICENSE\.[a-z]+", item["name"]), bid)
        paths.add(f"{bid}/{item['name']}")
    require(not (base / bid).is_symlink(), bid)
    actual = set()
    for f in (base / bid).rglob("*"):
        require(not f.is_symlink(), f"Symlink in {bid}")
        if f.is_file():
            actual.add(f.relative_to(base).as_posix())
    require(actual == paths, f"Unexpected or missing files: {bid}")
    paths.add(f"_oracle/{bid}.py")
    files = {}
    for name in paths:
        path = base / name
        require(not path.is_symlink() and path.resolve().is_relative_to(base.resolve()), name)
        files[name] = path.read_text(encoding="utf-8")
    require(manifest_entry(record, files) == bug, f"Manifest or file checksum mismatch: {bid}")
    require(files[f"{bid}/{TEST}"] == test_source(record), f"Test recipe mismatch: {bid}")
    require(files[f"{bid}/{TARGET}"] != files[bug["oracle"]], f"Identical oracle: {bid}")
    return files


def labels(record: dict) -> set[str]:
    return {v for c in record["cases"] for v in c["labels"]}


def audit(record: dict, text: str) -> dict:
    """Exact entity and character offsets over the annotated subject and test files."""
    entity = record["sensitive_data_type"]
    masker, vault = Masker(), TokenVault()
    expected = {(m.start(), m.end(), entity)
                for v in labels(record) for m in re.finditer(re.escape(v), text)}
    result = masker.mask(text, vault)
    found = {(s.start, s.end, s.entity) for s in result.spans}
    restored, unknown = masker.unmask(result.text, vault)
    triggers = [c for c in record["cases"] if c["regression"]]
    require(0 < len(triggers) < len(record["cases"]), "Need regression and control cases")
    for case in triggers:
        value = case["input"]
        require(value in case["labels"] and value in text and value not in result.text,
                "Regression input not fully masked")
        require([(s.entity, s.value) for s in masker.detect(value)] == [(entity, value)],
                "Wrong type or partial match on regression input")
    require(restored == text and not unknown, "Mask round trip failed")
    return {"triggers": len(triggers), "tp": len(expected & found), "fn": len(expected - found),
            "fp": len(found - expected), "round_trip": True}


class ReviewedProcess:
    """For already network-isolated hosts only. No OS-level isolation is provided here.

    LocalSandbox uses POSIX shell expansions, unavailable on Windows. Run only the
    fixed pytest command, with fresh copies, isolated Python and the original canary.
    """

    timeout_s = 60

    def run(self, workdir: Path, command: str, canary: str | None = None) -> SandboxResult:
        require(command == evaluation_command(self.timeout_s) and canary, "Unexpected command")
        with tempfile.TemporaryDirectory() as td:
            temp = Path(td)
            for rel in (TARGET, TEST):
                (temp / rel).parent.mkdir(exist_ok=True)
                (temp / rel).write_bytes((workdir / rel).read_bytes())
            plugin = write_canary(temp, canary)
            args = [
                sys.executable, "-I", "-B", "-X", "utf8", "-c",
                "import sys, pytest; sys.path[:0] = ['.', sys.argv.pop(1)]; "
                "raise SystemExit(pytest.main())",
                plugin, "-p", f"p{canary}", "-p", "pytest_timeout", "-p", "no:cacheprovider",
                "-q", "tests", "--junitxml=junit.xml", "-o", f"timeout={self.timeout_s // 10}",
            ]
            env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ}
            env.update(TMP=td, TEMP=td, TMPDIR=td, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
            start = time.monotonic()
            proc = subprocess.run(args, cwd=temp, env=env, capture_output=True, encoding="utf-8",
                                  stdin=subprocess.DEVNULL, timeout=self.timeout_s)
            require((temp / "junit.xml").is_file(), f"Missing JUnit, exit {proc.returncode}")
            report = (temp / "junit.xml").read_text(encoding="utf-8")
            return SandboxResult(proc.returncode == 0, proc.returncode, proc.stdout + proc.stderr,
                                 time.monotonic() - start, backend="process",
                                 reports={"junit.xml": report})


def evaluation_command(timeout: int) -> str:
    from secure_autofix.agent.verify import instrument_command

    return instrument_command(TEST_CMD, test_timeout=timeout // 10)


class ExposureMeter(evaluation.Meter):
    """Count distinct synthetic values per outgoing request, without saving the prompt."""

    def __init__(self, inner, record):
        super().__init__(inner)
        self.record = record
        self.exposures = self.bracket_tokens = self.derived = 0
        self.variables = self.shape = self.context = False

    def complete(self, messages, **kw):
        text = "\n".join(m["content"] for m in messages)
        user = "\n".join(m["content"] for m in messages if m["role"] == "user")
        entity = self.record["sensitive_data_type"]
        self.context = "### subject.py" in text and "test_case_1" in text
        self.exposures += sum(v in text for v in labels(self.record))
        self.variables = "constants defined in a fixtures module" in text
        self.bracket_tokens += len(TOKEN_RE.findall(user))
        self.derived += sum(v in text for v in self.record.get("derived_probes", []))
        self.shape = "[Placeholder legend]" in text and all(
            describe_shape(entity, c["input"]) in text for c in self.record["cases"] if c["regression"]
        )
        return super().complete(messages, **kw)


def check_reports(cases, before, after) -> None:
    expected = {f"tests.test_cases::test_case_{i}": "failed" if c["regression"] else "passed"
                for i, c in enumerate(cases, 1)}
    require(before and before.results == expected, "Unexpected baseline JUnit IDs or outcomes")
    require(after and after.results == dict.fromkeys(expected, "passed"),
            "Expected identical JUnit IDs, all passing")


def run_oracle(record, bug, files, mode, sandbox) -> dict:
    bid = record["bug_id"]
    source = files[f"{bid}/{TARGET}"]
    fixed = files[bug["oracle"]]
    response = evaluation.oracle_response(source, fixed, TARGET)
    meter = ExposureMeter(ScriptedLLM([response]), record)
    gateway = evaluation.MeteredGateway(
        meter, Masker([]) if mode == "none" else Masker(),
        legend="shape" if mode == "legend_shape" else False,
        token_style="var" if mode == "token_var" else "token",
    )
    result = RepairAgent(gateway, sandbox, TEST_CMD, max_attempts=1).run(SUITE / bid)
    require(result.fixed and result.verification_mode == "structured" and meter.calls == 1,
            f"{bid}/{mode}: {result.status}, {result.verification_mode}")
    check_reports(record["cases"], result.baseline_report, result.final.verdict.report)
    require(result.changes[TARGET][1].rstrip("\n") == fixed.rstrip("\n"), "Wrong patch")
    require(not (gateway.leftover or gateway.unknown), "Restoration failure")
    require(meter.context, "Prompt missing target or regression test")
    expected = len(labels(record)) if mode == "none" else 0
    require(meter.exposures == expected, f"Unexpected literal exposure count: {meter.exposures}")
    require(meter.variables == (mode == "token_var") and meter.shape == (mode == "legend_shape"),
            "Wrong outbound representation")
    if mode in ("token", "legend_shape"):
        require(meter.bracket_tokens > 0, "No outbound tokens")
    return {"status": result.status, "verification": result.verification_mode,
            "before": result.baseline_report.results, "after": result.final.verdict.report.results,
            "raw_values": meter.exposures, "derived_probe_hits": meter.derived,
            "bracket_tokens": meter.bracket_tokens,
            "variables": meter.variables, "shape": meter.shape, "in_chars": meter.in_chars,
            "leftover": gateway.leftover, "unknown": gateway.unknown}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--oracle", action="store_true", help="Run both snapshots in four modes")
    parser.add_argument("--runner", choices=("docker", "process"), default="docker",
                        help="process requires an already isolated, network-disabled host")
    parser.add_argument("--out", type=Path, help="Write counts and JUnit outcomes only")
    args = parser.parse_args()
    bugs = json.loads((SUITE / "manifest.json").read_text(encoding="utf-8"))["bugs"]
    records = verify_index(load_sources(), bugs)
    output = {"kind": "oracle" if args.oracle else "static",
              "runner": args.runner if args.oracle else None, "bugs": {}, "errors": []}
    if args.oracle:
        sandbox = (build_sandbox("docker", timeout_s=120) if args.runner == "docker"
                   else ReviewedProcess())
    for record, bug in zip(records, bugs, strict=True):
        bid = record["bug_id"]
        files = check_files(SUITE, bug, record)
        row = output["bugs"][bid] = {}
        try:
            row["masking"] = audit(record, files[f"{bid}/{TARGET}"] + "\n" + files[f"{bid}/{TEST}"])
        except ValueError as exc:
            output["errors"].append(f"{bid}: {exc}")
        if args.oracle:
            for condition, mode in MODES.items():
                try:
                    row[condition] = run_oracle(record, bug, files, mode, sandbox)
                except (ValueError, subprocess.TimeoutExpired) as exc:
                    output["errors"].append(f"{bid}/{condition}: {exc}")
        print(bid, row.get("masking"), [c for c in MODES if c in row], flush=True)
    if args.out:
        args.out.parent.mkdir(exist_ok=True, parents=True)
        args.out.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
    for error in output["errors"]:
        print(error, file=sys.stderr)
    return int(bool(output["errors"]))


if __name__ == "__main__":
    sys.exit(main())
