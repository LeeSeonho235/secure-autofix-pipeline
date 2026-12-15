"""Check deterministic HTTP and JUnit fixtures without a model, credentials or Docker."""

import sys
from collections import Counter
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from kvalue_v3.hidden import suite  # noqa: E402
from kvalue_v3.plan import plan  # noqa: E402
from kvalue_v3.runner import evaluate  # noqa: E402
from kvalue_v3.simulation import sandbox, scenario_for, transport  # noqa: E402


def test_fixtures_do_not_restart_the_cycle_on_resume():
    jobs = plan()
    order = [scenario_for(j) for j in jobs]
    assert Counter(order) == {"first": 17, "retry": 17, "hidden_fail": 17,
                              "all_wrong": 17, "hidden_error": 16}
    assert [scenario_for(j) for j in plan()[23:]] == order[23:]
    assert order[:3] == ["first", "retry", "hidden_fail"]
    with pytest.raises(ValueError):
        transport(jobs[0], "unknown")


@pytest.mark.parametrize(("index", "tries", "first", "final", "hidden"), [
    (0, 1, True, True, "passed"),
    (1, 2, False, True, "passed"),
    (2, 1, True, True, "failed"),
    (3, 3, False, False, "not_run"),
    (4, 1, True, True, "infra_error"),
])
def test_repair_and_grade_boundaries(index, tries, first, final, hidden):
    job = plan()[index]
    fake = sandbox(job)
    hidden_names = [name.split("::")[-1] for name in suite(job["bug_id"])[1]]
    events = []
    run = fake.run

    def observed_run(workdir, command, canary=None):
        tests = (workdir / "tests/test_cases.py").read_text(encoding="utf-8")
        events.append("public" if tests == fake.inputs.public else "hidden")
        return run(workdir, command, canary)

    fake.run = observed_run

    class Client:
        def complete(self, messages, **kwargs):
            events.append("request")
            assert not any(name in m["content"] for m in messages for name in hidden_names)
            data = local.post("https://mock.invalid", json={"messages": messages}).json()
            self.last_usage = data["usage"]
            self.last_provider = data["provider"]
            return data["choices"][0]["message"]["content"]

    with httpx.Client(transport=transport(job), trust_env=False) as local:
        row, _ = evaluate(job, fake, Client())
    assert events == ["public"] + ["request", "public"] * tries + (["hidden"] if final else [])
    assert row["synthetic"] and row["kind"] == "synthetic"
    assert row["first_attempt_success"] is first and row["final_success"] is final
    assert row["hidden_test_result"] == hidden
    assert row["public_pass_hidden_fail"] is (hidden == "failed")
    assert row["api_requests"] == row["valid_responses"] == tries
    assert row["uncertain_requests"] == 0
    assert row["token_usage"] == {"input_tokens": 500 * tries, "output_tokens": 200 * tries,
                                  "reasoning_tokens": 20 * tries}
    assert row["cost"]["actual_cost"] == pytest.approx(0.0015 * tries)
