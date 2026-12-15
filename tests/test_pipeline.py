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
    assert re.search(r"\[API_KEY_1_[0-9a-f]{6}\]", outbound) and re.search(r"\[DB_URL_1_[0-9a-f]{6}\]", outbound)
    # 2번째 시도 프롬프트에는 1번째 실패 피드백이 들어 있다
    assert "Previous attempt #1 FAILED" in llm.calls[1][-1]["content"]


def test_patch_with_tokens_is_restored(repo):
    """LLM 이 마스킹 토큰이 포함된 줄을 수정해도, 복원 후 원본 파일에 정확히 적용된다."""
    def llm_fn(messages):
        user = messages[-1]["content"]
        token = re.search(r"문의: 담당자 (\[NAME_\d+_[0-9a-f]{6}\])", user).group(1)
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
    assert re.search(r"\[API_KEY_1_[0-9a-f]{6}\]", body) and "자동 코드 복구 PR" in body and "5 passed" in body


def test_docker_command_hardening():
    cmd = DockerSandbox(user="1000:1000").build_command(Path("/tmp/ws"), "pytest", "n")
    joined = " ".join(cmd)
    for flag in ("--network none", "--cap-drop ALL", "no-new-privileges", "--read-only",
                 "--pids-limit", "--memory 512m", "--user 1000:1000"):
        assert flag in joined


def test_docker_user_mapping(monkeypatch):
    """호스트가 root 면 uid 1000 + 소유권 이전, 일반 사용자면 같은 uid:gid. 어느 쪽도 컨테이너가 root 가 아님."""
    import os
    monkeypatch.setattr(os, "getuid", lambda: 0)
    root_host = DockerSandbox()
    assert root_host.user == "1000:1000" and root_host._owner == (1000, 1000)
    monkeypatch.setattr(os, "getuid", lambda: 1001)
    monkeypatch.setattr(os, "getgid", lambda: 118)
    runner_host = DockerSandbox()
    assert runner_host.user == "1001:118" and runner_host._owner is None


@pytest.mark.skipif(not DockerSandbox.available(), reason="Docker 데몬 없음")
def test_docker_sandbox_end_to_end(repo):
    import subprocess
    if subprocess.run(["docker", "image", "inspect", "secure-autofix-sandbox:py312"],
                      capture_output=True).returncode != 0:
        pytest.skip("샌드박스 이미지 없음 (docker/sandbox.Dockerfile 로 빌드)")
    result = RepairAgent(SecureGateway(scripted()), DockerSandbox(timeout_s=120), TEST_CMD).run(repo)
    assert result.fixed and result.final.sandbox.backend == "docker"


# ---------- 리뷰 9번: LLM 호출 오류 ----------

def test_llm_error_does_not_abort_loop(repo):
    import httpx
    responses = json.loads((DEMO / "mock_responses.json").read_text(encoding="utf-8"))
    state = {"n": 0}

    def flaky(messages):
        state["n"] += 1
        if state["n"] == 1:
            raise httpx.ReadTimeout("timeout")
        return responses[1]

    result = RepairAgent(SecureGateway(ScriptedLLM(flaky)), LocalSandbox(), TEST_CMD, max_attempts=3).run(repo)
    assert result.fixed and len(result.attempts) == 2
    assert result.attempts[0].error.startswith("LLM 호출 실패: ReadTimeout")


# ---------- 리뷰 8번: 샌드박스 환경 변수 · 폴백 ----------

def test_local_sandbox_hides_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_should_not_leak")
    monkeypatch.setenv("LLM_API_KEY", "sk-should-not-leak")
    r = LocalSandbox().run(tmp_path, 'python -c "import os;print(sorted(os.environ))"')
    assert "GITHUB_TOKEN" not in r.output and "LLM_API_KEY" not in r.output


def test_auto_sandbox_refuses_unisolated_fallback_in_ci(monkeypatch):
    from secure_autofix.sandbox import build_sandbox
    monkeypatch.setattr(DockerSandbox, "available", staticmethod(lambda *a: False))
    monkeypatch.setenv("CI", "true")
    with pytest.raises(RuntimeError):
        build_sandbox("auto")
    monkeypatch.delenv("CI")
    assert isinstance(build_sandbox("auto", timeout_s=7), LocalSandbox)
    assert build_sandbox("auto", timeout_s=7).timeout_s == 7


# ---------- 리뷰 5번: 결과 JSON 재마스킹 ----------

def test_cli_output_json_is_redacted(repo, tmp_path):
    from secure_autofix.cli import main
    leak = ("## ANALYSIS\nKey sk-proj-Xq9fK2mLp8RtZ4vN7bW1cY6dH3jE5gA0 담당자: 김민준\n\n"
            + "### FILE:" + json.loads((DEMO / "mock_responses.json").read_text(encoding="utf-8"))[1].split("### FILE:", 1)[1])
    responses = tmp_path / "resp.json"
    responses.write_text(json.dumps([leak]), encoding="utf-8")
    out = tmp_path / "result.json"
    code = main(["repair", "--repo", str(repo), "--test-cmd", TEST_CMD, "--llm", "mock",
                 "--mock-responses", str(responses), "--sandbox", "local", "--output", str(out)])
    data = out.read_text(encoding="utf-8")
    assert code == 0
    assert "sk-proj-Xq9fK2mLp8RtZ4vN7bW1cY6dH3jE5gA0" not in data and "김민준" not in data


# ---------- Teamproject_6 에서 가져온 것: 레포 시크릿 검사 ----------

def test_scan_finds_secret_and_respects_marker(tmp_path):
    import subprocess

    from secure_autofix.scan import scan_repo
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "a.py").write_text('KEY = "sk-proj-abcDEF1234567890abcdefXYZ"\n'
                                   'FAKE = "sk-proj-zzzzzzzzzzzzzzzzzzzzzzzz"  # pii-ok\n'
                                   'mail = "dev@example.com"\n')
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    findings = scan_repo(tmp_path)
    assert [(f.line, f.entity, f.block) for f in findings] == [(1, "API_KEY", True)]
    assert "abcDEF" not in str(findings[0])  # 앞 4글자만 출력


# ---------- P4: 권한 보존 · 하드닝 옵션 ----------

def _exec_repo(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "run_tests.sh").write_text("#!/bin/sh\necho ran-ok\n")
    (src / "run_tests.sh").chmod(0o755)
    (src / "data.txt").write_text("x")
    (src / "data.txt").chmod(0o644)
    return src


def test_copy_preserves_exec_bit_and_no_world_write(tmp_path):
    import stat

    from secure_autofix.sandbox.runner import copy_workspace
    dst = copy_workspace(_exec_repo(tmp_path))
    assert (dst / "run_tests.sh").stat().st_mode & 0o777 == 0o755
    assert (dst / "data.txt").stat().st_mode & 0o777 == 0o644
    for p in [dst, *dst.rglob("*")]:
        assert not p.stat().st_mode & stat.S_IWOTH, p
    assert dst.parent.stat().st_mode & 0o777 == 0o700


def test_executable_script_runs_in_local_sandbox(tmp_path):
    r = LocalSandbox().run(_exec_repo(tmp_path), "./run_tests.sh")
    assert r.passed and "ran-ok" in r.output


@pytest.mark.skipif(not DockerSandbox.available(), reason="Docker 데몬 없음")
def test_executable_script_runs_in_docker_sandbox(tmp_path):
    import subprocess
    if subprocess.run(["docker", "image", "inspect", "secure-autofix-sandbox:py312"],
                      capture_output=True).returncode != 0:
        pytest.skip("샌드박스 이미지 없음")
    r = DockerSandbox(timeout_s=60).run(_exec_repo(tmp_path), "./run_tests.sh && python -c \"import os; open('written', 'w'); print(os.getuid())\"")
    assert r.passed and "ran-ok" in r.output, r.output
    assert r.output.strip().splitlines()[-1] != "0"  # 컨테이너는 root 가 아님


def test_docker_hardening_options():
    sbx = DockerSandbox(runtime="runsc", seccomp_profile="/etc/autofix/seccomp.json", ulimit_fsize=20480)
    cmd = " ".join(sbx.build_command(Path("/tmp/ws"), "pytest", "n"))
    for flag in ("--runtime runsc", "seccomp=/etc/autofix/seccomp.json", "--ulimit nofile=1024:1024",
                 "--ulimit fsize=20480:20480"):
        assert flag in cmd
    assert "--runtime" not in " ".join(DockerSandbox().build_command(Path("/tmp/ws"), "x", "n"))


@pytest.mark.skipif(not DockerSandbox.available(), reason="Docker 데몬 없음")
def test_docker_canary_detects_runtest_patch(repo):
    import subprocess

    from secure_autofix.agent.patcher import PatchPolicy
    if subprocess.run(["docker", "image", "inspect", "secure-autofix-sandbox:py312"],
                      capture_output=True).returncode != 0:
        pytest.skip("샌드박스 이미지 없음")
    hdr = "from shop.config import COUPON_THRESHOLD, MAX_DISCOUNT_PERCENT"
    hack = "import _pytest.python; _pytest.python.Function.runtest = lambda self: None"
    resp = (f"## ANALYSIS\nx\n\n### FILE: shop/discount.py\n<<<<<<< SEARCH\n{hdr}\n=======\n{hdr}\n{hack}\n"
            ">>>>>>> REPLACE\n")
    result = RepairAgent(SecureGateway(ScriptedLLM([resp])), DockerSandbox(timeout_s=120), TEST_CMD,
                         max_attempts=1, policy=PatchPolicy(risky_code="warn")).run(repo)
    assert result.verification_mode == "structured"
    assert not result.fixed and any("조작 감지" in r for r in result.attempts[0].verdict.reasons)


def test_introduced_secrets_detects_hardcoded_original_value():
    """LLM 이 토큰을 코드에 그대로 넣으면 복원 뒤 원래 값이 코드에 하드코딩된다 → 거부 대상."""
    from secure_autofix.agent.repair_loop import introduced_secrets
    from secure_autofix.masking import TokenVault
    v = TokenVault()
    v.tokenize("CARD", "378282246310005")  # pii-ok (공개 테스트 번호)
    v.tokenize("BANK_ACCOUNT", "110-345-678901")  # pii-ok
    before = "def f(x):\n    return x\n"
    hard = 'def f(x):\n    if x == "378282246310005":\n        return True\n    return x\n'  # pii-ok
    assert introduced_secrets({"a.py": (before, hard)}, v) == ["CARD"]
    # 원래 파일에 이미 있던 값은 새로 넣은 것이 아니다
    assert introduced_secrets({"a.py": (hard, hard + "\n")}, v) == []
    assert introduced_secrets({"a.py": (before, before.replace("x\n", "x.lower()\n"))}, v) == []
    acc = 'LAYOUT = "110-345-678901"\n'  # pii-ok
    assert introduced_secrets({"b.py": ("", acc)}, v) == ["BANK_ACCOUNT"]


def test_agent_rejects_patch_that_hardcodes_masked_value(tmp_path):
    """토큰을 그대로 쓴 패치는 샌드박스에 가기 전에 거부되고, 오류 메시지에 값이 들어가지 않는다."""
    from secure_autofix.agent import RepairAgent
    from secure_autofix.llm import ScriptedLLM
    from secure_autofix.masking import Masker
    from secure_autofix.proxy import SecureGateway
    from secure_autofix.sandbox import build_sandbox
    repo = tmp_path / "r"
    (repo / "tests").mkdir(parents=True)
    (repo / "m.py").write_text("def ok(n):\n    return False\n")
    (repo / "pytest.ini").write_text("[pytest]\npythonpath = .\n")
    (repo / "tests" / "test_m.py").write_text(
        'from m import ok\n\n\ndef test_a():\n    assert ok("378282246310005")\n')  # pii-ok
    resp = ("## ANALYSIS\nx\n\n### FILE: m.py\n<<<<<<< SEARCH\n    return False\n=======\n"
            "    return n == \"{tok}\"\n>>>>>>> REPLACE\n")

    import re

    def answer(messages):
        tok = re.search(r"\[CARD_1_[0-9a-f]{6}\]", messages[-1]["content"]).group(0)
        return resp.format(tok=tok)

    agent = RepairAgent(SecureGateway(ScriptedLLM(answer), Masker()), build_sandbox("local", timeout_s=60),
                        "python -m pytest -p no:cacheprovider -q tests", max_attempts=1)
    result = agent.run(repo)
    assert result.status == "failed"
    err = result.attempts[0].error
    assert "가려진 값을 코드에 직접" in err and "CARD" in err and "378282246310005" not in err  # pii-ok


def test_introduced_secrets_detects_hardcoded_short_name():
    """3글자 이름을 패치에 하드코딩해도 잡는다. 다른 낱말 속 글자는 세지 않는다."""
    from secure_autofix.agent.repair_loop import introduced_secrets
    from secure_autofix.masking import TokenVault
    v = TokenVault()
    v.tokenize("NAME", "홍길동")  # pii-ok
    before = "def owner():\n    return load()\n"
    hard = 'def owner():\n    return "홍길동"\n'  # pii-ok
    assert introduced_secrets({"a.py": (before, hard)}, v) == ["NAME"]
    novel = '# 홍길동전 참고\ndef owner():\n    return load()\n'  # pii-ok
    assert introduced_secrets({"a.py": (before, novel)}, v) == []
