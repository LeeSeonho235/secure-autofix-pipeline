"""Static checks only. Simulated reports exercise artifact acceptance without running Docker."""

import json
import re
import sys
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


def test_manual_docker_only_with_pinned_actions():
    assert CONFIG["on"] == {"workflow_dispatch": None}
    assert CONFIG["permissions"] == {"contents": "read"}
    assert set(CONFIG["jobs"]) == {"verify"} and JOB["runs-on"] == "ubuntu-24.04"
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
                 "curl ", "wget ", "github.event", "--runner process"):
        assert term not in WORKFLOW.lower()
    assert "docker image inspect" in COMMANDS and "python docker/v3_report.py" in COMMANDS
    assert "validate_kvalue_v3.py --oracle --out eval_out/v3/oracle.json" in COMMANDS
    assert "eval_kvalue_v3.py verify --runner docker --out eval_out/v3/hidden.json" in COMMANDS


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
    # In-memory fixture only. This is NOT evidence of a Linux run.
    oracle = v3_report.read(ROOT / "docs/prereg/results/2026-12-15-kvalue-v3/oracle.json")
    oracle.update(runner="docker", synthetic=True)
    hidden = v3_report.read(ROOT / "docs/prereg/results/2026-12-15-kvalue-v3-hidden/hidden.json")
    hidden.update(runner="docker", synthetic=True)
    return oracle, hidden


def test_summary_exports_only_metadata_and_counts(simulated):
    oracle, hidden = simulated
    hidden["log"] = oracle["text"] = "DO_NOT_COPY"
    summary = v3_report.summarize(oracle, hidden, "sha256:" + "f" * 64, "a" * 40)
    assert summary["oracle_structured_fixed"] == {"C0": 7, "C2": 7, "C2v": 7, "C6": 7}
    assert summary["hidden_passed"] == sum(b["total"] for b in hidden["bugs"].values())
    assert summary["controls_detected"] == 7 and summary["control_hidden_failures"] == 9
    assert "DO_NOT_COPY" not in json.dumps(summary)


@pytest.mark.parametrize("problem", ["missing", "runner", "structure", "junit", "leak", "hidden",
                                     "control", "unseen", "undetected"])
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
    with pytest.raises(ValueError):
        v3_report.summarize(oracle, hidden, "sha256:" + "f" * 64, "a" * 40)
