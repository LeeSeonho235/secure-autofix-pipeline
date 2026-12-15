"""Static checks only. Simulated reports exercise artifact acceptance without running Docker."""

import json
import re
import sys
from fnmatch import fnmatchcase
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "docker"))

import v3_report  # noqa: E402

WORKFLOW = (ROOT / ".github/workflows/kvalue-v3.yml").read_text(encoding="utf-8")
CONFIG = yaml.safe_load(WORKFLOW)
JOB = CONFIG["jobs"]["verify"]
STEPS = JOB["steps"]
COMMANDS = "\n".join(s.get("run", "") for s in STEPS)


def test_verification_push_scope_and_manual_dispatch():
    events = CONFIG["on"]
    assert set(events) == {"workflow_dispatch", "push"}
    suite = events["workflow_dispatch"]["inputs"]["suite"]
    assert suite["default"] == "phase5" and suite["options"] == ["phase5", "phase4", "phase3"]
    push = events["push"]
    assert set(push) == {"branches", "paths"}
    assert push["branches"] == ["feat/kvalue-v3-external-benchmark"]

    def selected(path):
        include = False
        for pattern in push["paths"]:
            if fnmatchcase(path, pattern.removeprefix("!")):
                include = not pattern.startswith("!")
        return include

    for path in (
        ".github/workflows/kvalue-v3.yml", "docker/v3.Dockerfile", "docker/v3_report.py",
        "docker/v3-host.lock", "docker/v3-tests.lock", "scripts/validate_kvalue_v3.py",
        "scripts/eval_kvalue_v3.py", "scripts/eval_repair.py", "scripts/kvalue_v3/runner.py",
        "src/secure_autofix/sandbox/runner.py", "tests/test_v3_workflow.py",
        "benchmarks/repair/kvalue_v3/manifest.json", "benchmarks/repair/kvalue_v3_hidden/freeze.json",
        "docs/prereg/results/2026-12-15-kvalue-v3/oracle.json",
        "docs/prereg/results/2026-12-15-kvalue-v3-hidden/hidden.json",
    ):
        assert selected(path), path
    for path in ("docs/kvalue_v3_phase3_report.md", "docs/kvalue_v3_progress.md",
                 "benchmarks/repair/kvalue_v3/README.md", "README.md"):
        assert not selected(path), path


def test_docker_only_with_pinned_actions():
    assert CONFIG["permissions"] == {"contents": "read"}
    assert set(CONFIG["jobs"]) == {"verify", "checkpoint", "resume", "phase5"}
    assert JOB["if"] == "github.event_name == 'workflow_dispatch' && inputs.suite == 'phase3'"
    assert JOB["runs-on"] == "ubuntu-24.04"
    uses = [step for step in STEPS if "uses" in step]
    assert [step["uses"].split("@")[0] for step in uses] == [
        "actions/checkout", "actions/setup-python", "actions/upload-artifact",
    ]
    assert all(re.fullmatch(r"actions/[\w-]+@[a-f0-9]{40}", s["uses"]) for s in uses)
    assert uses[0]["with"]["persist-credentials"] is False
    assert uses[1]["with"]["python-version"] == "3.12.14"
    assert uses[2]["with"]["path"] == "eval_out/v3/summary.json"
    assert uses[2]["with"]["if-no-files-found"] == "error"
    for term in ("secrets", "api_key", "openrouter", "eval.yml", "eval_repair.py", "--llm",
                 "curl ", "wget ", "github.event.", "--runner process", "--live"):
        assert term not in WORKFLOW.lower()
    assert "docker image inspect" in COMMANDS and "python docker/v3_report.py" in COMMANDS
    assert 'test "$(git rev-parse HEAD)" = "$GITHUB_SHA"' in COMMANDS
    assert "sha256sum eval_out/v3/summary.json" in COMMANDS
    assert "validate_kvalue_v3.py --oracle --runner docker --out eval_out/v3/oracle.json" in COMMANDS
    assert "eval_kvalue_v3.py verify --runner docker --out eval_out/v3/hidden.json" in COMMANDS


def test_phase4_transfers_only_synthetic_state_on_demand():
    start, resume = (CONFIG["jobs"][k] for k in ("checkpoint", "resume"))
    assert start["if"] == "github.event_name == 'workflow_dispatch' && inputs.suite == 'phase4'"
    assert resume["needs"] == "checkpoint"
    assert CONFIG["concurrency"]["cancel-in-progress"] is False
    for job in (start, resume):
        assert job["runs-on"] == "ubuntu-24.04"
        assert job["steps"][0]["with"]["persist-credentials"] is False
        for step in job["steps"]:
            if "uses" in step:
                assert re.fullmatch(r"actions/[\w-]+@[a-f0-9]{40}", step["uses"])
            for line in step.get("run", "").splitlines():
                if "run_kvalue_v3.py" in line:
                    assert "--simulate" in line
    assert start["steps"][-1]["with"]["path"] == "eval_out/v3/state.sqlite"
    assert resume["steps"][-1]["with"]["path"] == "eval_out/v3/phase4.json"
    assert "--restore-sha256" in WORKFLOW and "--docker --limit 3" in WORKFLOW
    assert "needs.checkpoint.outputs.artifact" in WORKFLOW and "sha256sum --check" in WORKFLOW


def test_phase5_push_is_offline_and_scoped():
    job = CONFIG["jobs"]["phase5"]
    assert job["if"] == "github.event_name == 'push' || inputs.suite == 'phase5'"
    assert job["steps"][0]["with"]["persist-credentials"] is False
    assert job["steps"][-1]["with"]["path"] == "eval_out/phase5/*.json"
    commands = "\n".join(step.get("run", "") for step in job["steps"])
    assert "check_kvalue_v3_provider.py --simulate" in commands
    assert "run_kvalue_v3.py dry-run --docker" in commands
    assert not any(word in commands for word in ("--oracle", "new --", "resume --", "--live"))
    for step in job["steps"]:
        if "uses" in step:
            assert re.fullmatch(r"actions/[\w-]+@[a-f0-9]{40}", step["uses"])


def test_pinned_linux_wheels_and_image():
    dockerfile = (ROOT / "docker/v3.Dockerfile").read_text(encoding="utf-8")
    assert re.match(r"FROM python:3\.12\.14-slim-bookworm@sha256:[0-9a-f]{64}\n", dockerfile)
    assert "USER 1000:1000" in dockerfile
    assert "--platform linux/amd64 -f docker/v3.Dockerfile" in COMMANDS
    for name, source in [("v3-host.lock", COMMANDS), ("v3-tests.lock", dockerfile)]:
        assert "--require-hashes --only-binary=:all:" in source and name in source
        lines = (ROOT / "docker" / name).read_text(encoding="utf-8").splitlines()
        pins = [line for line in lines if not line.startswith("#")]
        assert pins and all(re.fullmatch(r"[\w-]+==[\d.]+ --hash=sha256:[0-9a-f]{64}", line)
                            for line in pins)


@pytest.fixture
def simulated():
    # Isolated in-memory fixtures exercise the two raw producer contracts.
    # They never enter a real results directory or the artifact upload.
    oracle = {"kind": "oracle", "runner": "docker", "bugs": {}, "errors": []}
    hidden = {"kind": "verification", "runner": "docker", "bugs": {}, "controls": {}, "errors": []}
    frozen = v3_report.read(ROOT / "benchmarks/repair/kvalue_v3_hidden/freeze.json")
    for record in v3_report.read(ROOT / "benchmarks/repair/kvalue_v3/sources.json")["candidates"]:
        if record["decision"] != "selected":
            continue
        bid = record["bug_id"]
        row = oracle["bugs"][bid] = {"masking": record["masking_counts"]}
        before = {f"tests.test_cases::test_case_{i}": "failed" if case["regression"] else "passed"
                  for i, case in enumerate(record["cases"], 1)}
        labels = {v for case in record["cases"] for v in case["labels"]}
        for mode in v3_report.MODES:
            row[mode] = {
                "status": "fixed", "verification": "structured", "before": before,
                "after": dict.fromkeys(before, "passed"), "leftover": 0, "unknown": 0,
                "raw_values": len(labels) if mode == "C0" else 0, "variables": mode == "C2v",
                "shape": mode == "C6", "bracket_tokens": int(mode in ("C2", "C6")),
                "derived_probe_hits": 0, "in_chars": 200,
            }
        n = frozen[bid]["total"]
        failures = 2 if bid in ("pydantic_luhn_carry", "pydantic_name_email_quote") else 1
        hidden["bugs"][bid] = {"total": n, "passed": n, "failed": 0}
        hidden["controls"][bid] = {
            "public_passed": len(before), "repair_attempts": 1, "public_pass_hidden_fail": True,
            "hidden_failed": failures, "hidden_passed": n - failures,
        }
    hidden["negative_control"] = hidden["controls"]["pydantic_name_email_quote"].copy()
    return oracle, hidden


def test_summary_exports_only_metadata_and_counts(simulated):
    oracle, hidden = simulated
    hidden["log"] = oracle["text"] = "DO_NOT_COPY"
    summary = v3_report.summarize(oracle, hidden, "sha256:" + "f" * 64, "a" * 40)
    assert summary["runner"] == "docker" and summary["synthetic"] is False
    assert summary["image_id"] == "sha256:" + "f" * 64 and summary["commit"] == "a" * 40
    assert summary["base_image"].split("@")[1] == summary["base_image_digest"]
    assert summary["oracle_total"] == 28 and summary["control_public_passed"] == 23
    assert summary["oracle_structured_fixed"] == {"C0": 7, "C2": 7, "C2v": 7, "C6": 7}
    assert summary["hidden_passed"] == sum(b["total"] for b in hidden["bugs"].values())
    assert summary["controls_detected"] == 7 and summary["control_hidden_failures"] == 9
    assert summary["control_hidden_failures_by_bug"] == {
        bid: row["hidden_failed"] for bid, row in hidden["controls"].items()
    }
    assert summary["windows_comparison"]["grading_match"] is True
    assert summary["windows_comparison"]["differences"].keys() == {"diagnostics"}
    assert "DO_NOT_COPY" not in json.dumps(summary)


def test_preserve_changed_per_bug_failures_even_when_total_matches(simulated):
    oracle, hidden = simulated
    for bid, change in [("email_role_typo", 1), ("pydantic_luhn_carry", -1)]:
        hidden["controls"][bid]["hidden_failed"] += change
        hidden["controls"][bid]["hidden_passed"] -= change
    summary = v3_report.summarize(oracle, hidden, "sha256:" + "f" * 64, "a" * 40)
    assert summary["control_hidden_failures"] == 9
    assert summary["windows_comparison"]["grading_match"] is False
    diff = summary["windows_comparison"]["differences"]["control_hidden_failures_by_bug"]
    assert diff["linux"]["email_role_typo"] == 2 and diff["windows"]["email_role_typo"] == 1


@pytest.mark.parametrize("source", [0, 1])
@pytest.mark.parametrize("marker", [{"synthetic": True}, {"runner": "process"}])
def test_reject_cross_runner_or_synthetic_reports(simulated, source, marker):
    simulated[source].update(marker)
    with pytest.raises(ValueError):
        v3_report.summarize(*simulated, "sha256:" + "f" * 64, "a" * 40)


@pytest.mark.parametrize("image,commit", [("ubuntu", "a" * 40), ("sha256:" + "f" * 64, "HEAD")])
def test_reject_unpinned_identity(simulated, image, commit):
    with pytest.raises(ValueError):
        v3_report.summarize(*simulated, image, commit)


@pytest.mark.parametrize("problem", ["missing", "runner", "structure", "junit", "leak", "hidden",
                                     "control", "unseen", "undetected", "mixed", "counter",
                                     "tokens", "round_trip", "empty", "wrong_type"])
def test_reject_incomplete_or_inconsistent_reports(simulated, problem):
    oracle, hidden = simulated
    bid = "pydantic_name_email_quote"
    row = oracle["bugs"][bid]
    if problem == "missing":
        del row["C2"]
    elif problem == "runner":
        hidden["runner"] = "process"
    elif problem == "structure":
        row["C2"]["verification"] = "exit_code_only"
    elif problem == "junit":
        row["C2"]["after"] = {}
    elif problem == "leak":
        row["C6"]["raw_values"] = 1
    elif problem == "hidden":
        hidden["bugs"][bid]["passed"] -= 1
    elif problem == "control":
        hidden["negative_control"]["hidden_failed"] = 0
    elif problem == "unseen":
        del hidden["controls"]["domain_label_63"]
    elif problem == "undetected":
        hidden["controls"]["email_role_typo"]["hidden_failed"] = 0
    elif problem == "mixed":
        row["C2"]["synthetic"] = True
    elif problem == "counter":
        del row["C0"]["derived_probe_hits"]
    elif problem == "tokens":
        row["C6"]["bracket_tokens"] = 0
    elif problem == "round_trip":
        row["masking"]["round_trip"] = False
    elif problem == "empty":
        row["C2v"]["in_chars"] = 0
    elif problem == "wrong_type":
        hidden["controls"]["email_role_typo"]["repair_attempts"] = True
    with pytest.raises(ValueError):
        v3_report.summarize(oracle, hidden, "sha256:" + "f" * 64, "a" * 40)
