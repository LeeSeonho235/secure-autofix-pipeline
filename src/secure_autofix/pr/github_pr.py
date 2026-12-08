"""검증된 패치를 브랜치로 커밋하고 GitHub PR 을 연다 (머지는 사람이 한다)."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx

from ..agent.repair_loop import RepairResult, apply_result
from ..masking import Masker, TokenVault

PR_LABEL = "autofix"


def _redact(text: str, masker: Masker | None) -> str:
    """PR 본문은 GitHub 에 남으므로, 원인 분석/로그에 섞인 민감정보를 다시 가린다."""
    if masker is None:
        return text
    return masker.mask(text, TokenVault()).text


def _summary_line(text: str) -> str:
    """로그의 마지막 의미 있는 줄 (예: pytest 의 '1 failed, 4 passed in 0.02s')."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1].replace("|", "/") if lines else ""


def _attempt_note(a) -> str:
    if a.verdict and a.verdict.reasons:
        return "; ".join(a.verdict.reasons).replace("|", "/")
    return _summary_line(a.error)


def render_pr_body(result: RepairResult, test_command: str, masker: Masker | None = None,
                   ci_run_url: str | None = None) -> str:
    final = result.final
    files = "\n".join(f"- `{p}`" for p in sorted(result.changes)) or "- (없음)"
    masked = result.masking_summary()
    masked_rows = "\n".join(f"| {k} | {v} |" for k, v in sorted(masked.items())) or "| - | 0 |"
    attempts_rows = "\n".join(
        f"| {a.number} | {'✅ 통과' if a.passed else '❌ 실패'} | "
        f"{(a.sandbox.duration_s if a.sandbox else 0):.1f}s | "
        f"{_redact(_attempt_note(a), masker)[:100]} |"
        for a in result.attempts
    )
    base = result.baseline_report
    final_rep = final.verdict.report if final and final.verdict else None
    if result.verification_mode == "structured" and base:
        verify_desc = (f"- 검증 방식: **JUnit 리포트 비교** (기준 실행과 테스트 ID 단위 비교)\n"
                       f"- 기준: {base.summary()}\n"
                       f"- 수정 후: {final_rep.summary() if final_rep else '-'}")
    else:
        verify_desc = ("- 검증 방식: ⚠️ **종료 코드만 (구조화 검증 불가)** — 테스트 리포트(JUnit)를 얻지 못했습니다. "
                       "테스트 수 감소 · skip 증가 같은 꼼수를 걸러내지 못하므로 리뷰 시 특히 주의하세요.")
    backend = final.sandbox.backend if final and final.sandbox else "-"
    env_desc = ("Docker 컨테이너 (네트워크 차단, 권한 제거, 리소스 제한)" if backend == "docker"
                else "로컬 프로세스 (격리 없음, 개발용)")
    test_tail = final.sandbox.tail(3000) if final and final.sandbox else ""

    return f"""## 🤖 자동 코드 복구 PR

> 이 PR 은 CI 실패를 감지한 복구 에이전트가 생성했습니다. **반드시 사람이 리뷰한 뒤 머지하세요.**
{f"> 실패한 CI 실행: {ci_run_url}" if ci_run_url else ""}

### 원인 분석
{_redact(final.analysis if final else "", masker) or "(분석 없음)"}

### 변경 파일
{files}

### 샌드박스 검증 결과
- 테스트 명령: `{test_command}`
- 실행 환경: {env_desc}
{verify_desc}

| 시도 | 결과 | 소요 | 비고 |
|---|---|---|---|
{attempts_rows}

<details><summary>최종 테스트 로그</summary>

```
{_redact(test_tail, masker)}
```
</details>

### 🔒 보안 프록시 마스킹 통계
외부 LLM 으로 전송되기 전에 아래 항목이 토큰으로 치환되었습니다. 원본 값은 외부로 전송되지 않았습니다.

| 엔티티 | 개수 |
|---|---|
{masked_rows}

---
세션 ID: `{result.session_id}`
"""


@dataclass
class PRInfo:
    branch: str
    url: str | None
    number: int | None
    body: str


def _git(repo: Path, *args: str) -> str:
    p = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 실패: {p.stderr.strip()}")
    return p.stdout.strip()


class GitHubPRCreator:
    def __init__(self, repo_path: Path, github_repo: str | None = None, token: str | None = None,
                 base_branch: str | None = None, api_url: str = "https://api.github.com",
                 masker: Masker | None = None):
        self.repo = Path(repo_path)
        self.github_repo = github_repo or os.getenv("GITHUB_REPOSITORY", "")
        self.token = token or os.getenv("GITHUB_TOKEN", "")
        self.base = base_branch or os.getenv("GITHUB_BASE_REF") or os.getenv("GITHUB_REF_NAME") or "main"
        self.api = api_url.rstrip("/")
        self.masker = masker or Masker()

    def create(self, result: RepairResult, test_command: str, dry_run: bool = False,
               ci_run_url: str | None = None) -> PRInfo:
        if not result.fixed:
            raise ValueError("검증을 통과한 패치만 PR 로 올릴 수 있습니다")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        branch = f"autofix/{stamp}-{result.session_id[:6]}"
        body = render_pr_body(result, test_command, self.masker, ci_run_url)
        first_line = (result.final.analysis.splitlines() or ["CI 실패 자동 수정"])[0] if result.final else ""
        title = f"[autofix] {_redact(first_line, self.masker)[:70] or 'CI 실패 자동 수정'}"

        if dry_run:
            return PRInfo(branch, None, None, body)

        _git(self.repo, "checkout", "-b", branch)
        apply_result(self.repo, result)
        _git(self.repo, "add", "--", *result.changes.keys())
        _git(self.repo, "-c", "user.name=secure-autofix[bot]",
             "-c", "user.email=secure-autofix@users.noreply.github.com",
             "commit", "-m", f"{title}\n\nsession: {result.session_id}")
        _git(self.repo, "push", "origin", branch)

        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json"}
        r = httpx.post(f"{self.api}/repos/{self.github_repo}/pulls", headers=headers, timeout=30,
                       json={"title": title, "head": branch, "base": self.base, "body": body,
                             "draft": False})
        r.raise_for_status()
        pr = r.json()
        httpx.post(f"{self.api}/repos/{self.github_repo}/issues/{pr['number']}/labels",
                   headers=headers, json={"labels": [PR_LABEL]}, timeout=30)
        return PRInfo(branch, pr.get("html_url"), pr.get("number"), body)
