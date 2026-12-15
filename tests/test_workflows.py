"""P3: 워크플로 공급망 · 토큰 범위 정적 검사, PR 번들 분리."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
import yaml

ROOT = Path(__file__).parent.parent
WORKFLOWS = [ROOT / ".github/workflows/ci.yml", ROOT / ".github/workflows/demo.yml",
             ROOT / "examples/workflows/autofix-on-failure.yml", ROOT / ".github/workflows/eval.yml",
             ROOT / ".github/workflows/live-demo.yml"]
DEMO = ROOT / "examples" / "buggy_shop"


def steps(path):
    return [s for job in yaml.safe_load(path.read_text())["jobs"].values() for s in job["steps"]]


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_actions_pinned_by_sha(path):
    for s in steps(path):
        if "uses" in s:
            assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", s["uses"]), s["uses"]


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_checkout_does_not_persist_credentials(path):
    for s in steps(path):
        if s.get("uses", "").startswith("actions/checkout@"):
            assert s.get("with", {}).get("persist-credentials") is False


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_no_untrusted_expressions_in_run(path):
    for s in steps(path):
        assert "${{ github.event" not in s.get("run", ""), s.get("name")


def test_autofix_token_scoping():
    by_name = {s.get("name", ""): s for s in steps(WORKFLOWS[2])}
    repair = next(s for n, s in by_name.items() if n.startswith("Repair"))
    create = next(s for n, s in by_name.items() if n.startswith("Create PR"))
    assert "GITHUB_TOKEN" not in repair.get("env", {}) and "LLM_API_KEY" in repair["env"]
    assert "GITHUB_TOKEN" in create["env"] and "LLM_API_KEY" not in create["env"]
    install = next(s for n, s in by_name.items() if n.startswith("Install"))
    assert "@${AUTOFIX_REF}" in install["run"] and "AUTOFIX_REF" in install["run"].split("pip")[0]


def test_autofix_template_write_token_only_in_create_pr_job():
    """쓰기 권한은 LLM 키가 없는 PR 생성 job 에만. LLM 코드가 실행되는 repair job 에는 쓰기 토큰이 없다."""
    wf = yaml.safe_load(WORKFLOWS[2].read_text())
    assert wf["permissions"] == {"contents": "read"}
    repair, create = wf["jobs"]["repair"], wf["jobs"]["create-pr"]
    assert "permissions" not in repair and "GITHUB_TOKEN" not in json.dumps(repair)
    assert create["permissions"] == {"contents": "write", "pull-requests": "write"}
    assert "LLM_API_KEY" not in json.dumps(create) and create["needs"] == "repair"
    # PR job 은 레포 코드를 실행하지 않는다 (테스트 · 빌드 · 의존성 설치 없음)
    runs = " ".join(s.get("run", "") for s in create["steps"])
    assert "pytest" not in runs and "docker" not in runs and "requirements" not in runs


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def test_bundle_then_create_pr(tmp_path, monkeypatch):
    from secure_autofix.agent import RepairAgent
    from secure_autofix.cli import main
    from secure_autofix.llm import ScriptedLLM
    from secure_autofix.proxy import SecureGateway
    from secure_autofix.sandbox import LocalSandbox

    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    repo = tmp_path / "work"
    shutil.copytree(DEMO, repo)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-q", "origin", "main")

    # 1) 토큰 없는 단계: 번들만 만든다
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    responses = json.loads((DEMO / "mock_responses.json").read_text(encoding="utf-8"))
    result = RepairAgent(SecureGateway(ScriptedLLM(responses)), LocalSandbox(),
                         "python -m pytest -p no:cacheprovider").run(repo)
    from secure_autofix.pr import build_bundle
    build_bundle(result, "pytest").save(tmp_path / "bundle")
    assert git(repo, "status", "--porcelain") == ""  # 작업 트리는 그대로

    # 2) 토큰 있는 단계: 번들로 PR 생성
    calls, push_env = [], {}
    real_run = subprocess.run

    def spy_run(args, *a, **kw):
        if args[:2] == ["git", "push"]:
            push_env.update(kw.get("env") or {})
            assert not any("token-xyz" in str(x) for x in args)  # 토큰은 명령줄에 없음
        return real_run(args, *a, **kw)

    monkeypatch.setattr(subprocess, "run", spy_run)
    monkeypatch.setattr(httpx, "post", lambda url, **kw: calls.append(url) or httpx.Response(
        201, json={"number": 3, "html_url": "u"}, request=httpx.Request("POST", url)))
    monkeypatch.setenv("GITHUB_TOKEN", "token-xyz")
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/shop")
    assert main(["create-pr", "--bundle", str(tmp_path / "bundle"), "--repo", str(repo), "--base-branch", "main"]) == 0
    assert any(b.startswith("autofix/") for b in git(remote, "branch").split())
    assert "AUTHORIZATION: basic" in push_env.get("GIT_CONFIG_VALUE_0", "")
    assert "token-xyz" not in (repo / ".git/config").read_text()
    assert calls[0].endswith("/repos/acme/shop/pulls")


def test_bundle_with_protected_path_is_rejected(tmp_path):
    from secure_autofix.agent.patcher import PatchError
    from secure_autofix.pr import GitHubPRCreator, PRBundle
    git(tmp_path, "init", "-q")
    bad = PRBundle("t", "b", "autofix/x", "s", {"tests/test_a.py": "def test(): pass\n"})
    with pytest.raises(PatchError):
        GitHubPRCreator(tmp_path, token="t").open(bad)


def test_create_pr_without_bundle_is_noop(tmp_path):
    from secure_autofix.cli import main
    assert main(["create-pr", "--bundle", str(tmp_path / "none"), "--repo", str(tmp_path)]) == 0


def test_eval_workflow_key_only_in_eval_step():
    wf = yaml.safe_load(WORKFLOWS[3].read_text())
    assert "secrets" not in json.dumps(wf["jobs"]["eval"].get("env", {}))
    eval_steps = [s for s in wf["jobs"]["eval"]["steps"] if "secrets." in json.dumps(s)]
    assert [s["name"] for s in eval_steps] == ["Run eval"]
    assert wf["permissions"] == {"contents": "read"}
    assert "secrets." not in json.dumps(wf["jobs"]["summary"])


def test_live_demo_splits_llm_key_and_write_token():
    wf = yaml.safe_load((ROOT / ".github/workflows/live-demo.yml").read_text())
    assert wf["permissions"] == {"contents": "read"}
    repair, create = wf["jobs"]["repair"], wf["jobs"]["create-pr"]
    assert "permissions" not in repair
    assert [s["name"] for s in repair["steps"] if "secrets." in json.dumps(s)] == ["Repair (GitHub 쓰기 권한 없음)"]
    assert "OPENROUTER" not in json.dumps(create) and create["permissions"]["contents"] == "write"
