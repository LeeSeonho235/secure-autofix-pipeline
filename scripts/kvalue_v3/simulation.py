"""Synthetic v3 fixtures. Only the HTTP transport and (optionally) JUnit are simulated."""

from __future__ import annotations

from dataclasses import dataclass
from xml.etree import ElementTree as ET

import httpx
from build_kvalue_v3 import SUITE, TARGET, TEST
from validate_kvalue_v3 import check_files, require

from secure_autofix.sandbox import SandboxResult

from .controls import EDITS, Control
from .hidden import suite
from .plan import plan
from .runner import catalog

_CYCLE = ("first", "retry", "hidden_fail", "all_wrong", "hidden_error")
_FAULTS = ("timeout", "429", "500", "empty", "missing_tokens", "missing_cost", "wrong_provider")


def scenario_for(job):
    """Choose deterministically by frozen slot so a fresh runner uses the same fixture."""
    return _CYCLE[plan().index(job) % len(_CYCLE)]


@dataclass(frozen=True)
class _Fixtures:
    record: dict
    public: str
    original: str
    wrong: str
    fixed: str
    incomplete: str


def _patches(bid) -> _Fixtures:
    record, bug = catalog()[bid]
    files = check_files(SUITE, bug, record)
    original, fixed = files[f"{bid}/{TARGET}"], files[bug["oracle"]]
    before, after = EDITS[bid]
    require(fixed.count(before) == 1, "Invalid control")
    # A syntactically valid edit that leaves all original failures intact. This
    # exercises the public test feedback path, including when using real Docker.
    wrong = original + "\npass\n"
    return _Fixtures(record, files[f"{bid}/{TEST}"], original, wrong, fixed,
                     fixed.replace(before, after))


def transport(job, scenario=None):
    """One mock transport per repair, with no request history or network fallback."""
    scenario = scenario_for(job) if scenario is None else scenario
    require(scenario in _CYCLE + _FAULTS, "Unknown synthetic scenario")
    inputs = _patches(job["bug_id"])
    attempts = 0

    def respond(request):
        nonlocal attempts
        attempts += 1
        if scenario == "timeout":
            raise httpx.ReadTimeout("Synthetic timeout", request=request)
        if scenario in ("429", "500"):
            return httpx.Response(int(scenario), json={"error": {"message": "Synthetic error"}})
        patch = inputs.incomplete if scenario == "hidden_fail" else inputs.fixed
        if scenario == "all_wrong" or (scenario == "retry" and attempts == 1):
            patch = inputs.wrong
        content = "   " if scenario == "empty" else Control(inputs.original, patch).response
        usage = {}
        if scenario != "missing_tokens":
            usage.update(prompt_tokens=500, completion_tokens=200,
                         completion_tokens_details={"reasoning_tokens": 20})
        if scenario != "missing_cost":
            usage["cost"] = 0.0015
        return httpx.Response(200, json={
            "model": job["model"],
            "provider": "Other" if scenario == "wrong_provider" else "Claude Platform on AWS",
            "choices": [{"message": {"role": "assistant", "content": content},
                         "finish_reason": "stop"}],
            "usage": usage,
        })

    return httpx.MockTransport(respond)


class SyntheticSandbox:
    """Create fixture JUnit only for recognized inputs. Never execute candidate code."""

    timeout_s = 120

    def __init__(self, job, scenario):
        self.bid = job["bug_id"]
        self.scenario = scenario
        self.inputs = _patches(self.bid)

    def run(self, workdir, command, canary=None):
        source = (workdir / TARGET).read_text(encoding="utf-8")
        tests = (workdir / TEST).read_text(encoding="utf-8")
        inputs = self.inputs
        require(canary and source in (inputs.original, inputs.wrong, inputs.fixed, inputs.incomplete),
                "Unexpected synthetic input")
        if tests == inputs.public:
            buggy = source in (inputs.original, inputs.wrong)
            failures = {f"test_case_{i}": buggy and case["regression"]
                        for i, case in enumerate(inputs.record["cases"], 1)}
        else:
            hidden, ids = suite(self.bid)
            require(tests == hidden and source in (inputs.fixed, inputs.incomplete),
                    "Unexpected hidden input")
            if self.scenario == "hidden_error":
                return SandboxResult(False, 2, "", 0, backend="synthetic", reports={})
            failures = {name.split("::")[-1]: source == inputs.incomplete and i == 0
                        for i, name in enumerate(sorted(ids))}
        root = ET.Element("testsuite")
        for name, failed in failures.items():
            case = ET.SubElement(root, "testcase", classname="tests.test_cases", name=name)
            if failed:
                ET.SubElement(case, "failure")
        marker = ET.SubElement(root, "testcase", classname="marker", name=f"test_{canary}")
        ET.SubElement(marker, "failure")
        return SandboxResult(False, 1, "tests/test_cases.py:1: synthetic result", 0,
                             backend="synthetic",
                             reports={"junit.xml": ET.tostring(root, encoding="unicode")})


def sandbox(job, scenario=None):
    return SyntheticSandbox(job, scenario_for(job) if scenario is None else scenario)
