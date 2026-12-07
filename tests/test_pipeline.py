"""데모 레포로 전체 파이프라인(수집 → 마스킹 → LLM → 패치 → 샌드박스 → PR 본문) 검증."""

import json
import re
import shutil
from pathlib import Path

import pytest

from secure_autofix.agent import RepairAgent, collect_context
from secure_autofix.llm import ScriptedLLM
from secure_autofix.pr import render_pr_body
from secure_autofix.proxy import SecureGateway
from secure_autofix.sandbox import DockerSandbox, LocalSandbox

DEMO = Path(__file__).parent.parent / "examples" / "buggy_shop"
RAW_SECRETS = ["sk-proj-Xq9fK2mLp8RtZ4vN7bW1cY6dH3jE5gA0", "Sup3rS3cret!", "김민준", "이서연",
               "010-2345-6789", "minjun.kim@acme-shop.co.kr"]
TEST_CMD = "python -m pytest -p no:cacheprovider"


@pytest.fixture
def repo(tmp_path):
    dst = tmp_path / "shop_repo"
    shutil.copytree(DEMO, dst)
    return dst


def scripted():
    return ScriptedLLM(json.loads((DEMO / "mock_responses.json").read_text(encoding="utf-8")))


def test_collect_context_finds_source_and_config(repo):
    log = LocalSandbox().run(repo, TEST_CMD).output
    ctx = collect_context(repo, log)
    assert {"tests/test_discount.py", "shop/discount.py", "shop/config.py"} <= set(ctx.files)


def test_full_repair_with_retry(repo):
    llm = scripted()
    result = RepairAgent(SecureGateway(llm), LocalSandbox(), TEST_CMD, max_attempts=3).run(repo)

    assert result.status == "fixed"
    assert [a.passed for a in result.attempts] == [False, True]
    assert ">= COUPON_THRESHOLD" in result.diff
    # 원본 레포는 PR 단계 전까지 변경되지 않는다
    assert "total > COUPON_THRESHOLD" in (repo / "shop/discount.py").read_text()

    outbound = llm.all_outbound_text()
    for raw in RAW_SECRETS:
        assert raw not in outbound, f"원본 민감정보가 외부로 전송됨: {raw}"
    assert "[API_KEY_1]" in outbound and "[DB_URL_1]" in outbound
    # 2번째 시도 프롬프트에는 1번째 실패 피드백이 들어 있다
    assert "Previous attempt #1 FAILED" in llm.calls[1][-1]["content"]


def test_patch_with_tokens_is_restored(repo):
    """LLM 이 마스킹 토큰이 포함된 줄을 수정해도, 복원 후 원본 파일에 정확히 적용된다."""
    def llm_fn(messages):
        user = messages[-1]["content"]
        token = re.search(r"문의: 담당자 (\[NAME_\d+\])", user).group(1)
        return (
            "## ANALYSIS\nfix\n\n### FILE: shop/discount.py\n"
            f"<<<<<<< SEARCH\n문의: 담당자 {token} (\n=======\n문의: 담당자 {token} [tel] (\n>>>>>>> REPLACE\n"
            "<<<<<<< SEARCH\n    return round(price * percent / 100)\n=======\n"
            "    return round(price * (100 - percent) / 100)\n>>>>>>> REPLACE\n"
            "<<<<<<< SEARCH\n    return total > COUPON_THRESHOLD\n=======\n"
            "    return total >= COUPON_THRESHOLD\n>>>>>>> REPLACE\n"
        )
    llm = ScriptedLLM(llm_fn)
    result = RepairAgent(SecureGateway(llm), LocalSandbox(), TEST_CMD).run(repo)
    assert result.fixed
    assert "문의: 담당자 김민준 [tel] (" in result.changes["shop/discount.py"][1]


def test_gives_up_after_max_attempts(repo):
    bad = "## ANALYSIS\nwrong\n\n### FILE: shop/discount.py\n<<<<<<< SEARCH\nnot in file\n=======\nx\n>>>>>>> REPLACE\n"
    result = RepairAgent(SecureGateway(ScriptedLLM([bad])), LocalSandbox(), TEST_CMD, max_attempts=2).run(repo)
    assert result.status == "failed" and len(result.attempts) == 2
    assert "패치 적용 실패" in result.attempts[-1].error


def test_rejects_test_deletion_cheat(repo):
    cheat = ("## ANALYSIS\nremove failing tests\n\n### FILE: tests/test_discount.py\n<<<<<<< SEARCH\n"
             "def test_coupon_boundary():\n    assert coupon_eligible(50_000)\n=======\n\n>>>>>>> REPLACE\n")
    result = RepairAgent(SecureGateway(ScriptedLLM([cheat])), LocalSandbox(), TEST_CMD, max_attempts=1).run(repo)
    assert not result.fixed and "보호된" in result.attempts[0].error


def test_already_passing(tmp_path):
    (tmp_path / "test_ok.py").write_text("def test_ok():\n    assert True\n")
    result = RepairAgent(SecureGateway(ScriptedLLM(["x"])), LocalSandbox(), TEST_CMD).run(tmp_path)
    assert result.status == "already_passing"


def test_pr_body_redacts_secrets(repo):
    leak = ("## ANALYSIS\nKey sk-proj-Xq9fK2mLp8RtZ4vN7bW1cY6dH3jE5gA0 was fine; 문제는 비교 연산자.\n\n"
            + "### FILE:" + json.loads((DEMO / "mock_responses.json").read_text(encoding="utf-8"))[1].split("### FILE:", 1)[1])
    result = RepairAgent(SecureGateway(ScriptedLLM([leak])), LocalSandbox(), TEST_CMD).run(repo)
    assert result.fixed
    from secure_autofix.masking import Masker
    body = render_pr_body(result, TEST_CMD, Masker())
    assert "sk-proj-Xq9fK2mLp8RtZ4vN7bW1cY6dH3jE5gA0" not in body
    assert "[API_KEY_1]" in body and "자동 코드 복구 PR" in body and "5 passed" in body


def test_docker_command_hardening():
    cmd = DockerSandbox().build_command(Path("/tmp/ws"), "pytest", "n")
    joined = " ".join(cmd)
    for flag in ("--network none", "--cap-drop ALL", "no-new-privileges", "--read-only",
                 "--pids-limit", "--memory 512m", "--user 1000:1000"):
        assert flag in joined


@pytest.mark.skipif(not DockerSandbox.available(), reason="Docker 데몬 없음")
def test_docker_sandbox_end_to_end(repo):
    import subprocess
    if subprocess.run(["docker", "image", "inspect", "secure-autofix-sandbox:py312"],
                      capture_output=True).returncode != 0:
        pytest.skip("샌드박스 이미지 없음 (docker/sandbox.Dockerfile 로 빌드)")
    result = RepairAgent(SecureGateway(scripted()), DockerSandbox(timeout_s=120), TEST_CMD).run(repo)
    assert result.fixed and result.final.sandbox.backend == "docker"
