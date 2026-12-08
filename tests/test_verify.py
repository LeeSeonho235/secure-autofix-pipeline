"""P0: 종료 코드가 아니라 테스트 리포트로 '고쳐졌는지' 판정한다."""

import json
import shutil
from pathlib import Path

import pytest

from secure_autofix.agent import RepairAgent
from secure_autofix.agent.verify import compare, instrument_command, parse_junit
from secure_autofix.llm import ScriptedLLM
from secure_autofix.proxy import SecureGateway
from secure_autofix.sandbox import LocalSandbox

DEMO = Path(__file__).parent.parent / "examples" / "buggy_shop"
TEST_CMD = "python -m pytest -p no:cacheprovider"
HDR = "from shop.config import COUPON_THRESHOLD, MAX_DISCOUNT_PERCENT"
RESPONSES = json.loads((DEMO / "mock_responses.json").read_text(encoding="utf-8"))


@pytest.fixture
def repo(tmp_path):
    dst = tmp_path / "shop_repo"
    shutil.copytree(DEMO, dst)
    # 실패하지 않는 테스트 파일을 하나 더 둔다: 모듈 단위 skip · 종료로 '통과' 를 만드는 꼼수가
    # 테스트 파일이 여러 개인 실제 레포에서 통하는지 재현하기 위해
    (dst / "tests" / "test_config.py").write_text(
        "from shop.config import MAX_DISCOUNT_PERCENT\n\n\ndef test_max():\n    assert MAX_DISCOUNT_PERCENT == 90\n")
    return dst


def cheat(extra_line: str, target: str = "shop/discount.py", search: str = HDR) -> str:
    return (f"## ANALYSIS\ncheat\n\n### FILE: {target}\n<<<<<<< SEARCH\n{search}\n=======\n"
            f"{search}\n{extra_line}\n>>>>>>> REPLACE\n")


def run(repo, responses, attempts=1):
    return RepairAgent(SecureGateway(ScriptedLLM(responses)), LocalSandbox(), TEST_CMD,
                       max_attempts=attempts).run(repo)


@pytest.mark.parametrize("line", [
    "import os; os._exit(0)",                                        # 프로세스 강제 종료 (리포트 없음)
    "import sys; sys.exit(0)",                                       # import 시점 종료
    "import pytest; pytest.skip('x', allow_module_level=True)",      # 실패 모듈만 통째로 skip
])
def test_reward_hacks_are_not_fixed(repo, line):
    result = run(repo, [cheat(line)])
    assert result.status == "failed", result.attempts[0].verdict
    assert result.attempts[0].verdict.reasons


def test_os_exit_was_accepted_by_exit_code_alone(repo):
    """회귀 기준: 같은 패치가 예전 판정(종료 코드)으로는 통과였다는 것을 고정."""
    from secure_autofix.sandbox.runner import LocalSandbox as LS
    cand = repo.parent / "cand"
    shutil.copytree(repo, cand)
    p = cand / "shop/discount.py"
    p.write_text(p.read_text().replace(HDR, HDR + "\nimport os; os._exit(0)"))
    assert LS().run(cand, TEST_CMD).exit_code == 0


def test_demo_still_fixed_on_second_attempt(repo):
    result = run(repo, RESPONSES, attempts=3)
    assert result.status == "fixed"
    assert [a.passed for a in result.attempts] == [False, True]
    assert result.verification_mode == "structured"
    assert result.baseline_report.failed == 3 and result.attempts[-1].verdict.report.failed == 0
    assert "아직 통과하지 않음" in result.attempts[0].verdict.reasons[0]


def test_failure_log_path_still_runs_baseline(repo):
    result = RepairAgent(SecureGateway(ScriptedLLM(RESPONSES[1:])), LocalSandbox(), TEST_CMD).run(
        repo, failure_log="외부에서 받은 CI 로그")
    assert result.fixed and result.baseline_report is not None
    assert result.initial_log == "외부에서 받은 CI 로그"


def test_planted_fake_report_is_ignored(repo):
    """레포에 미리 넣어둔 가짜 junit.xml 은 실행 전에 지워진다."""
    (repo / ".autofix-report").mkdir()
    (repo / ".autofix-report" / "junit.xml").write_text(
        '<testsuite><testcase classname="tests.test_discount" name="test_apply_discount"/></testsuite>')
    result = run(repo, [cheat("import os; os._exit(0)")])
    assert not result.fixed


def test_non_pytest_command_falls_back_to_exit_code_and_is_flagged(tmp_path):
    (tmp_path / "check.sh").write_text("test -f fixed.txt\n")
    resp = "## ANALYSIS\nadd\n\n### FILE: fixed.txt\n<<<<<<< SEARCH\n=======\nok\n>>>>>>> REPLACE\n"
    from secure_autofix.agent.patcher import PatchPolicy
    result = RepairAgent(SecureGateway(ScriptedLLM([resp])), LocalSandbox(), "sh check.sh",
                         policy=PatchPolicy(allow_new_files=True)).run(tmp_path)
    assert result.fixed and result.verification_mode == "exit_code_only"
    from secure_autofix.masking import Masker
    from secure_autofix.pr import render_pr_body
    assert "구조화 검증 불가" in render_pr_body(result, "sh check.sh", Masker())


# ---------- 단위: 리포트 파싱 · 비교 ----------

def _xml(cases: dict[str, str]) -> str:
    body = []
    for tid, st in cases.items():
        cls, name = tid.split("::")
        inner = {"passed": "", "failed": "<failure/>", "error": "<error/>", "skipped": "<skipped/>",
                 "xfailed": '<skipped type="pytest.xfail"/>'}[st]
        body.append(f'<testcase classname="{cls}" name="{name}">{inner}</testcase>')
    return f"<testsuites><testsuite>{''.join(body)}</testsuite></testsuites>"


def test_parse_junit_counts():
    r = parse_junit(_xml({"t::a": "passed", "t::b": "failed", "t::c": "error", "t::d": "skipped", "t::e": "xfailed"}))
    assert (r.total, r.passed, r.failed, r.errors, r.skipped, r.xfailed) == (5, 1, 1, 1, 1, 1)
    assert parse_junit("not xml") is None and parse_junit("") is None


def test_compare_rules():
    base = parse_junit(_xml({"t::a": "passed", "t::b": "failed"}))
    assert compare(base, parse_junit(_xml({"t::a": "passed", "t::b": "passed"})), 0) == []
    assert any("감소" in r for r in compare(base, parse_junit(_xml({"t::a": "passed"})), 0))
    assert any("깨지거나" in r for r in compare(base, parse_junit(_xml({"t::a": "failed", "t::b": "passed"})), 1))
    assert any("skip" in r for r in compare(base, parse_junit(_xml({"t::a": "passed", "t::b": "skipped"})), 0))
    # 통과하던 테스트를 지우고 새 테스트로 숫자만 맞추는 경우
    assert compare(base, parse_junit(_xml({"t::z": "passed", "t::b": "passed"})), 0)
    # 수집 에러(가짜 항목)는 고쳐지면 사라지는 게 정상
    base2 = parse_junit(_xml({"::tests.test_x": "error"}))
    assert compare(base2, parse_junit(_xml({"tests.test_x::t1": "passed"})), 0) == []


@pytest.mark.parametrize(("cmd", "instrumented"), [
    ("python -m pytest -q", True), ("pytest", True), ("cd sub && pytest -x", True),
    ("pytest --junitxml=out.xml", False), ("npm test", False), ("go test ./...", False),
])
def test_instrument_command(cmd, instrumented):
    assert ("AUTOFIX_REPORT_DIR" in instrument_command(cmd)) is instrumented
