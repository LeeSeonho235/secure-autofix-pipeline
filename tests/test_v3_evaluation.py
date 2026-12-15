"""Offline v3 contract tests. No external processes, credentials or model connections."""

import hashlib
import json
import sys
from pathlib import Path
from urllib.parse import quote

import pytest
from pydantic import TypeAdapter

from secure_autofix.llm import OpenAICompatibleClient
from secure_autofix.masking import TokenVault
from secure_autofix.sandbox import SandboxResult

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_kvalue_v3 import SUITE, TARGET, TEST  # noqa: E402
from eval_kvalue_v3 import analyze_table, main  # noqa: E402
from kvalue_v3.controls import EDITS, NAME, Control  # noqa: E402
from kvalue_v3.hidden import grade, suite  # noqa: E402
from kvalue_v3.records import Row, checked, resources, successes, totals  # noqa: E402
from kvalue_v3.runner import catalog, evaluate, preview, public_files  # noqa: E402
from kvalue_v3.telemetry import (  # noqa: E402
    CountedGateway,
    CounterClient,
    UncertainDispatch,
    measure,
    usage,
)
from validate_kvalue_v3 import labels  # noqa: E402

DOC = ROOT / "docs/kvalue_v3"
RESULTS = ROOT / "docs/prereg/results/2026-12-15-kvalue-v3-hidden"
JOB = dict(bug_id=NAME, condition="C2", repetition=1, session_id="fixture", max_attempts=3)
SECRET = "simulated-private-value@example.org"
PRIVATE = "simulated-credential-do-not-save"
RECORD, PUBLIC = public_files(NAME)
HIDDEN, IDS = suite(NAME)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_pins_and_negative_control_evidence():
    for name, expected in [
        ("manifest.json", "b989fed489b464f4abdb2b2628e5675b477f522785e47b0dccb7b0d9a8c10d4e"),
        ("sources.json", "064cc9ab3b6d2f16953b4c636d917525cea862d4b7b63bc829a688f9a230cc66"),
    ]:
        assert hashlib.sha256((SUITE / name).read_text(encoding="utf-8").encode()).hexdigest() == expected
    report = read(RESULTS / "hidden.json")
    assert report["runner"] == "process" and report["errors"] == []
    assert catalog().keys() == report["bugs"].keys() == report["controls"].keys() == EDITS.keys()
    for bid, (record, _) in catalog().items():
        total = len(suite(bid)[1])
        assert report["bugs"][bid] == dict(total=total, passed=total, failed=0)
        wrong = report["controls"][bid]
        assert wrong["public_passed"] == len(record["cases"])
        assert wrong["public_pass_hidden_fail"] and wrong["hidden_failed"] > 0
        assert wrong["hidden_failed"] + wrong["hidden_passed"] == total
    assert sum(r["total"] for r in report["bugs"].values()) == 35
    assert sum(r["hidden_failed"] for r in report["controls"].values()) == 9


class SimulatedSandbox:
    """Return controlled JUnit responses while observing actual RepairAgent workspaces."""

    timeout_s = 120

    def __init__(self, hidden="passed", baseline=True):
        self.hidden = hidden
        self.baseline = baseline
        self.steps = []
        self.paths = []
        self.files = []

    def run(self, workdir, command, canary=None):
        self.files.append({p.relative_to(workdir).as_posix() for p in workdir.rglob("*") if p.is_file()})
        tests = (workdir / TEST).read_text(encoding="utf-8")
        self.paths.append(workdir)
        if tests == PUBLIC[TEST]:
            self.steps.append("baseline" if len(self.steps) == 0 else "candidate")
            names = ["test_case_1", "test_case_2"]
            if self.hidden == "duplicate_public" and len(self.steps) == 2:
                names.append(names[1])
            marker = "failure" if len(self.steps) == 1 and self.baseline else ""
        elif tests == HIDDEN:
            self.steps.append("hidden")
            names = sorted(n.split("::")[-1] for n in IDS)
            marker = self.hidden if self.hidden in ("failure", "error", "skipped") else ""
            if self.hidden == "missing":
                names.pop()
            elif self.hidden == "duplicate":
                names.append(names[0])
        else:
            pytest.fail("unexpected tests")
        body = "".join(
            f'<testcase classname="tests.test_cases" name="{name}">'
            + (f"<{marker}/>" if marker and i == 0 else "")
            + "</testcase>" for i, name in enumerate(names)
        )
        if self.hidden != "canary" or tests != HIDDEN:
            body += f'<testcase classname="marker" name="test_{canary}"><failure/></testcase>'
        xml = f"<testsuite>{body}</testsuite>"
        if self.hidden == "xml" and tests == HIDDEN:
            xml = "<broken"
        return SandboxResult(False, 1, "tests/test_cases.py:4: failure", 0,
                             reports={"junit.xml": xml})


class Fixture:
    def __init__(self, mode="fixed"):
        self.mode = mode
        self.calls = 0
        self.saw_hidden = False
        self.saw_error = False

    def complete(self, messages, **kwargs):
        self.calls += 1
        text = json.dumps(messages)
        self.saw_hidden |= "alias@example.com" in text or any(n.split("::")[-1] in text for n in IDS)
        self.saw_error |= PRIVATE in text or SECRET in text
        if self.mode == "error":
            raise RuntimeError(SECRET + PRIVATE)
        self.last_usage = {"prompt_tokens": 100, "completion_tokens": 25,
                           "completion_tokens_details": {"reasoning_tokens": 5}}
        if self.mode == "always_fail" or (self.mode == "retry" and self.calls == 1):
            return "No patch"
        fixed = (SUITE / catalog()[NAME][1]["oracle"]).read_text(encoding="utf-8")
        return Control(PUBLIC[TARGET], fixed).response


def test_two_calls_separate_workspaces_and_no_hidden_feedback():
    client, sandbox = Fixture("retry"), SimulatedSandbox("failure")
    row, counts = evaluate(JOB, sandbox, client, rates=(1, 4))
    assert sandbox.steps == ["baseline", "candidate", "hidden"]
    assert all(files == {TARGET, TEST} for files in sandbox.files)
    assert len(set(sandbox.paths)) == 3 and not any(p.exists() for p in sandbox.paths)
    assert client.calls == row["repair_attempts"] == 2 and not client.saw_hidden
    assert row["api_requests"] == row["valid_responses"] == 2
    assert row["uncertain_requests"] == 0
    assert not row["first_attempt_success"] and row["final_success"]
    assert row["public_test_result"] == "passed" and row["hidden_test_result"] == "failed"
    assert not row["hidden_test_success"] and row["public_pass_hidden_fail"]
    assert counts == {"total": 3, "passed": 2, "failed": 1}
    assert row["execution_time"] >= 0
    assert row["token_usage"] == dict(input_tokens=200, output_tokens=50, reasoning_tokens=10)
    assert row["cost"]["estimated_cost"] == pytest.approx(400 / 1_000_000)
    assert [r["attempt"] for r in row["requests"]] == [1, 2]
    assert all(r["exposure_metrics"]["raw_exposure_count"] == 0 for r in row["requests"])
    assert "oracle patch" not in json.dumps(row)


@pytest.mark.parametrize("fault", ["missing", "duplicate", "skipped", "error", "canary", "xml"])
def test_incomplete_hidden_cannot_pass_or_count_as_overfitting(fault):
    with pytest.raises(ValueError):
        grade(NAME, PUBLIC[TARGET], SimulatedSandbox(fault))


def test_hidden_error_preserves_first_attempt_and_public_success():
    client = Fixture()
    row, counts = evaluate(JOB, SimulatedSandbox("missing"), client)
    assert row["first_attempt_success"] and row["final_success"] and client.calls == 1
    assert row["hidden_test_result"] == "infra_error" and counts is None
    assert row["hidden_test_success"] is None and not row["public_pass_hidden_fail"]
    assert row["api_requests"] == row["valid_responses"] == 1
    group = analyze_table([row])["groups"]["all"]
    assert group["conditions"]["C2"]["run_rates"]["hidden_failure_given_public_pass"]["rate"] is None


def test_bad_baseline_stops_before_dispatch():
    client = Fixture()
    row, counts = evaluate(JOB, SimulatedSandbox(baseline=False), client)
    assert row["status"] == "infra_error" and counts is None and client.calls == 0
    assert row["public_test_result"] == "unverified" and row["hidden_test_result"] == "not_run"


def test_duplicate_public_report_is_not_a_verified_fix():
    sandbox = SimulatedSandbox("duplicate_public")
    row, counts = evaluate(JOB, sandbox, Fixture())
    assert row["status"] == "infra_error" and not row["final_success"]
    assert counts is None and sandbox.steps == ["baseline", "candidate"]


def test_failed_public_never_gets_hidden_tests():
    sandbox = SimulatedSandbox()
    row, counts = evaluate(JOB, sandbox, Fixture("always_fail"))
    assert row["status"] == "failed" and row["repair_attempts"] == 3
    assert counts is None and sandbox.steps == ["baseline"] and row["hidden_test_success"] is None


def test_private_error_redacted_in_logs_history_and_output(caplog):
    client = Fixture("error")
    row, _ = evaluate(dict(JOB, condition="C0"), SimulatedSandbox(), client, rates=(1, 4))
    assert row["status"] == "infra_error" and row["cost"]["estimated_cost"] is None
    assert [r["outcome"] for r in row["requests"]] == ["call_error"]
    assert row["exposure_metrics"]["intentional_raw_count"] == len(labels(RECORD))
    assert client.calls == row["api_requests"] == row["uncertain_requests"] == 1
    assert row["valid_responses"] == 0
    assert not client.saw_error
    for value in (PRIVATE, SECRET, *labels(RECORD)):
        assert value not in caplog.text + json.dumps(row)


def test_blocked_before_client_is_not_an_exposure(monkeypatch):
    def block(*args):
        raise PermissionError(PRIVATE)

    monkeypatch.setattr(CountedGateway, "_assert_no_leak", block)
    client = Fixture()
    row, _ = evaluate(JOB, SimulatedSandbox(), client)
    assert row["status"] == "blocked" and client.calls == 0
    assert row["api_requests"] == row["valid_responses"] == row["uncertain_requests"] == 0
    assert row["exposure_metrics"]["gateway_blocks"] == 1
    assert row["exposure_metrics"]["raw_exposure_count"] == 0 and PRIVATE not in json.dumps(row)


@pytest.mark.parametrize(("mode", "responses"), [("fixed", 1), ("always_fail", 2), ("error", 0)])
def test_replayed_transport_error_is_independent_of_later_answers(monkeypatch, mode, responses):
    # Historical traces only. Let the synthetic agent replay its former retry behaviour
    # to prove even a subsequent passing patch cannot change the infrastructure verdict.
    original = CounterClient.complete

    def replay(self, messages, **kwargs):
        try:
            return original(self, messages, **kwargs)
        except UncertainDispatch:
            raise ValueError("fixture") from None

    monkeypatch.setattr(CounterClient, "complete", replay)

    class Trace(Fixture):
        def complete(self, messages, **kwargs):
            if not self.calls:
                self.calls += 1
                raise TimeoutError(PRIVATE)
            return super().complete(messages, **kwargs)

    client, sandbox = Trace(mode), SimulatedSandbox()
    row, counts = evaluate(JOB, sandbox, client, rates=(1, 4))
    assert ("candidate" in sandbox.steps) == (mode == "fixed")
    assert row["status"] == "infra_error" and row["public_test_result"] == "unverified"
    assert not row["final_success"] and not row["first_attempt_success"]
    assert counts is None and "hidden" not in sandbox.steps
    assert row["api_requests"] == client.calls == (2 if mode == "fixed" else 3)
    assert row["valid_responses"] == responses
    assert row["uncertain_requests"] == client.calls - responses
    assert row["cost"]["estimated_cost"] is None
    assert analyze_table([row])["groups"]["all"]["conditions"]["C2"]["available_runs"] == 0
    if mode == "fixed":
        # Old JSON rows with a late public success must not enter the available denominator.
        old = {k: v for k, v in row.items()
               if k not in ("api_requests", "valid_responses", "uncertain_requests")}
        old.update(status="fixed", final_success=True, public_test_result="passed",
                   hidden_test_result="passed", hidden_test_success=True)
        assert checked(old) == row and old["status"] == "fixed"


def test_successful_first_response_and_counter_integrity():
    row, _ = evaluate(JOB, SimulatedSandbox(), Fixture())
    assert row["api_requests"] == row["valid_responses"] == 1
    assert row["uncertain_requests"] == 0 and row["first_attempt_success"]
    assert row["final_success"] and row["hidden_test_success"]
    for key in ("api_requests", "valid_responses", "uncertain_requests"):
        with pytest.raises(ValueError, match="Invalid v3 result"):
            checked({**row, key: 2})


@pytest.mark.parametrize("fault", ["timeout", "empty"])
def test_no_automatic_retransmission_even_if_next_reply_would_fix(fault):
    class Interrupted(Fixture):
        def complete(self, messages, **kwargs):
            if not self.calls:
                self.calls += 1
                if fault == "empty":
                    return "   "
                raise TimeoutError(PRIVATE)
            return super().complete(messages, **kwargs)

    client = Interrupted()
    row, _ = evaluate(JOB, SimulatedSandbox(), client)
    assert client.calls == row["api_requests"] == row["uncertain_requests"] == 1
    assert row["status"] == "infra_error" and row["valid_responses"] == 0
    assert row["hidden_test_result"] == "not_run"


def test_probes_count_once_and_distinguish_intentional_disclosure():
    value = sorted(labels(RECORD))[0]
    text = f"{value} {value} {quote(value, safe='')} [EMAIL_1_123abc]"
    messages = [{"role": "user", "content": text}]
    raw = measure(messages, RECORD, "C0")
    masked = measure(messages, RECORD, "C2v")
    assert raw.raw_exposure_count == raw.intentional_raw_count == masked.masking_failure_count == 1
    assert raw.masking_failure_count == masked.intentional_raw_count == 0
    assert masked.derived_probe_hits == masked.unconverted_tokens == 1
    assert raw.unconverted_tokens == 0
    shape = preview(dict(JOB, condition="C6"))
    assert shape["exposure_metrics"]["shape_disclosures"] == len(labels(RECORD))
    assert shape["first_attempt_success"] is shape["cost"]["estimated_cost"] is None
    with pytest.raises(ValueError):
        analyze_table([shape])


def test_unknown_token_also_counted_as_leftover_only_once():
    vault = TokenVault()

    class BadResponse:
        def complete(self, messages):
            return f"### FILE: subject.py\n[EMAIL_9_{vault.tag}] EMAIL_1_{vault.tag}"

    gateway = CountedGateway(RECORD, "C2", BadResponse())
    gateway.chat([{"role": "user", "content": "fixture"}], vault=vault)
    counters = gateway.counts()
    assert counters.leftover_in_patch == counters.leftover_tokens == counters.restoration_failures == 2
    assert counters.unknown_tokens == 1


def test_missing_partial_and_stale_usage_do_not_become_zero():
    class Partial:
        last_usage = {"prompt_tokens": 10}

        def complete(self, messages):
            if not messages:
                self.last_usage = {"prompt_tokens": 8, "reasoning_tokens": 0}
            return "fixture"

    gateway = CountedGateway(RECORD, "C2", Partial())
    gateway.llm.complete([])
    assert totals(gateway.requests).input_tokens == 8
    assert totals(gateway.requests).output_tokens is None
    assert totals(gateway.requests).reasoning_tokens == 0
    gateway.llm.complete([{"role": "user", "content": "fixture"}])
    assert all(v is None for v in totals(gateway.requests).model_dump().values())
    client = object.__new__(OpenAICompatibleClient)
    client.last_usage = {"reasoning_tokens": 0}
    assert usage(client).reasoning_tokens is None


def test_success_requires_all_three_criteria():
    assert successes("fixed", 1, "structured") == (True, True)
    assert successes("fixed", 3, "structured") == (False, True)
    assert successes("fixed", 1, "exit_code_only") == (False, False)
    assert successes("failed", 1, "structured") == (False, False)


def test_schema_examples_and_missing_usage(tmp_path):
    path = tmp_path / "schema.json"
    assert main(["schema", "--out", str(path)]) == 0
    assert read(path) == read(DOC / "results.schema.json")
    assert read(path)["type"] == "array"
    examples = read(DOC / "synthetic.json")
    assert len(TypeAdapter(list[Row]).validate_python(examples)) == len(examples)
    assert all(checked(r) == r and r["synthetic"] and r["kind"] == "synthetic" for r in examples)
    assert analyze_table(examples)["groups"]["all"]["decision"] is None
    missing = preview(JOB)
    assert all(v is None for v in missing["token_usage"].values())
    assert resources([missing])["input_tokens"] == {"observed": 0, "total": None, "mean": None}


@pytest.mark.parametrize("field", ["raw_response", "prompt", "error", "provider", "model",
                                   "experiment_id", "token_usage", "requests", "cost"])
def test_result_allowlist_rejects_text_without_echo(field):
    row = read(DOC / "synthetic.json")[0]
    if field in ("cost", "token_usage"):
        row[field]["private"] = SECRET
    elif field == "requests":
        row[field][0]["error"] = SECRET
    else:
        row[field] = SECRET
    with pytest.raises(ValueError, match="^Invalid v3 result$"):
        checked(row)
