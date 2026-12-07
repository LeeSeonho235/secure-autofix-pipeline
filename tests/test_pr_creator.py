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
