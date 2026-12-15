"""Grade the final subject in a fresh workspace with an independent JUnit report."""

from __future__ import annotations

import ast
import json
import secrets
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

from build_kvalue_v3 import SUITE, TARGET, TEST, digest
from validate_kvalue_v3 import evaluation_command, require

from secure_autofix.agent.verify import parse_junit, split_canary
from secure_autofix.sandbox import Sandbox

HIDDEN = SUITE.parent / "kvalue_v3_hidden"
FREEZE_SHA256 = "cf995e98b77dedf84b0810b01fc345f5c4d7df470189f1dc3ac916ceee641228"


def suite(bug_id: str) -> tuple[str, set[str]]:
    frozen = (HIDDEN / "freeze.json").read_text(encoding="utf-8")
    require(digest(frozen.encode()) == FREEZE_SHA256, "Changed hidden index")
    pins = json.loads(frozen)
    require(bug_id in pins and bug_id.isidentifier(), "Unknown hidden suite")
    path = HIDDEN / f"{bug_id}.py"
    require(not path.is_symlink(), "Unexpected hidden path")
    tests = path.read_text(encoding="utf-8")
    require(digest(tests.encode()) == pins[bug_id]["sha256"], "Hidden suite hash mismatch")
    names = [n.name for n in ast.parse(tests).body
             if isinstance(n, ast.FunctionDef) and n.name.startswith("test_")]
    require(len(set(names)) == len(names) == pins[bug_id]["total"] > 0, "Hidden test count")
    return tests, {"tests.test_cases::" + name for name in names}


def grade(bug_id: str, final_source: str, sandbox: Sandbox) -> dict:
    """Only the chosen source crosses this boundary. Never return logs, code or test names."""
    tests, expected = suite(bug_id)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        (root / TARGET).write_text(final_source, encoding="utf-8")
        (root / TEST).parent.mkdir()
        (root / TEST).write_text(tests, encoding="utf-8")
        canary = secrets.token_hex(6)
        result = sandbox.run(root, evaluation_command(sandbox.timeout_s), canary=canary)
    xml = result.reports.get("junit.xml")
    report, marker = split_canary(parse_junit(xml), canary)
    # The intentionally failing canary makes pytest return 1 even for a perfect patch.
    require(not result.timed_out and result.exit_code == 1 and marker == "failed" and report,
            "Invalid hidden run")
    require(len(list(ET.fromstring(xml).iter("testcase"))) == len(expected) + 1
            and set(report.results) == expected
            and report.passed + report.failed == len(expected), "Incomplete hidden JUnit")
    return {"total": report.total, "passed": report.passed, "failed": report.failed}
