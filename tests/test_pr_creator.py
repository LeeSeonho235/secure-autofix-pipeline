"""PR 생성 경로: 브랜치 생성 → 커밋 → push → GitHub API 호출 (API 는 가짜로 대체)."""

import json
import shutil
import subprocess
from pathlib import Path

import httpx

from secure_autofix.agent import RepairAgent
from secure_autofix.llm import ScriptedLLM
from secure_autofix.pr import GitHubPRCreator
from secure_autofix.proxy import SecureGateway
from secure_autofix.sandbox import LocalSandbox

DEMO = Path(__file__).parent.parent / "examples" / "buggy_shop"


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def test_create_pr_pushes_branch_and_calls_api(tmp_path, monkeypatch):
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    repo = tmp_path / "work"
    shutil.copytree(DEMO, repo)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-q", "origin", "main")

    llm = ScriptedLLM(json.loads((DEMO / "mock_responses.json").read_text(encoding="utf-8")))
    result = RepairAgent(SecureGateway(llm), LocalSandbox(), "python -m pytest -p no:cacheprovider").run(repo)
    assert result.fixed

    calls = []

    def fake_post(url, **kw):
        calls.append((url, kw.get("json")))
        return httpx.Response(201, json={"number": 7, "html_url": "https://github.com/acme/shop/pull/7"},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    pr = GitHubPRCreator(repo, github_repo="acme/shop", token="t", base_branch="main").create(
        result, "python -m pytest")

    assert pr.number == 7 and pr.branch.startswith("autofix/")
    assert pr.branch in git(remote, "branch")
    assert "total >= COUPON_THRESHOLD" in git(remote, "show", f"{pr.branch}:shop/discount.py")
    url, payload = calls[0]
    assert url.endswith("/repos/acme/shop/pulls")
    assert payload["base"] == "main" and payload["head"] == pr.branch
    assert payload["title"].startswith("[autofix]")
    assert calls[1][1] == {"labels": ["autofix"]}


KR_DEMO = Path(__file__).parent.parent / "examples" / "kr_signup"


def test_live_demo_flow_in_subdirectory(tmp_path, monkeypatch):
    """Live Demo 와 같은 흐름: 저장소 안 하위 폴더(examples/kr_signup)를 고치고, 그 폴더 기준 번들로 PR 을 연다.
    외부로 나간 메시지에 원래 개인정보가 없어야 한다."""
    from secure_autofix.cli import main as cli_main
    from secure_autofix.pr import PRBundle

    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "work"
    shutil.copytree(KR_DEMO, root / "examples" / "kr_signup")
    git(root, "init", "-q", "-b", "main")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    git(root, "remote", "add", "origin", str(remote))
    git(root, "push", "-q", "origin", "main")
    sub = root / "examples" / "kr_signup"
    out = tmp_path / "out"
    rc = cli_main(["repair", "--repo", str(sub), "--test-cmd", "python -m pytest -p no:cacheprovider -q tests",
                   "--llm", "mock", "--mock-responses", str(sub / "mock_responses.json"), "--sandbox", "local",
                   "--save-outbound", str(out / "outbound.jsonl"), "--output", str(out / "result.json"),
                   "--pr-bundle", str(out / "bundle")])
    assert rc == 0 and json.loads((out / "result.json").read_text())["status"] == "fixed"
    sent = (out / "outbound.jsonl").read_text(encoding="utf-8")
    for raw in ("5937-2214", "4821-7730", "minjun.kim", "김민준", "박서연"):  # pii-ok (데모용 가짜 값)
        assert raw not in sent
    assert "[Placeholder legend]" in sent

    monkeypatch.setattr(httpx, "post", lambda url, **kw: httpx.Response(
        201, json={"number": 3, "html_url": "https://github.com/acme/demo/pull/3"}, request=httpx.Request("POST", url)))
    pr = GitHubPRCreator(sub, github_repo="acme/demo", token="t", base_branch="main").open(
        PRBundle.load(out / "bundle"))
    fixed = git(remote, "show", f"{pr.branch}:examples/kr_signup/signup/contact.py")
    assert 'digits.startswith("82")' in fixed
