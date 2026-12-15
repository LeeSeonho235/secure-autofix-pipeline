"""검증된 패치를 브랜치로 커밋하고 GitHub PR 을 연다 (머지는 사람이 한다)."""

from __future__ import annotations

import base64
import json
import os
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import httpx

from ..agent.patcher import PatchPolicy, _check_real_path
from ..agent.repair_loop import RepairResult
from ..masking import Masker, TokenVault

PR_LABEL = "autofix"
UNVERIFIED_LABEL = "autofix-unverified"


def needs_extra_review(result: RepairResult) -> list[str]:
    """PR 을 draft 로 올려야 하는 이유 (비어 있으면 일반 PR)."""
    why = []
    if result.verification_mode != "structured":
        why.append("테스트 리포트(JUnit)를 얻지 못해 **종료 코드만으로 검증**했습니다 (구조화 검증 불가)")
    if result.final and result.final.warnings:
        why.append("패치에 테스트 실행을 조작할 수 있는 코드가 있습니다: " + "; ".join(result.final.warnings[:5]))
    return why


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

    caution = needs_extra_review(result)
    caution_block = ("> [!WARNING]\n> **검증이 약한 PR 입니다 (draft).** 아래 이유로 자동 검증을 그대로 믿기 어렵습니다.\n"
                     + "".join(f"> - {_redact(c, masker)}\n" for c in caution) + "\n") if caution else ""
    return f"""{caution_block}## 🤖 자동 코드 복구 PR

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
외부 LLM 으로 전송되기 전에 탐지기가 찾은 아래 값들이 토큰으로 치환되었습니다.

| 엔티티 | 개수 |
|---|---|
{masked_rows}

{_standin_section(result)}

---
세션 ID: `{result.session_id}`
"""


_VERDICT_KO = {"checked": "검사함", "partial": "일부 검사 (대역을 못 만든 값 있음)",
               "fallback": "같은 실패 재현 실패 → 로그 대신 실패 테스트 목록만 전송", "skipped": "바꿀 값 없음"}


def _standin_section(result: RepairResult) -> str:
    if not result.standin:
        return ("### 🔍 대역 검사\n꺼짐. 실패 로그에서 코드가 바꾼 모양의 값(파생 값)은 검사하지 않았습니다 "
                "(`--standin-check K` 로 켤 수 있습니다).")
    rows = "\n".join(
        f"| {'첫 실패 로그' if i == 0 else f'재시도 로그 {i}'} | {_VERDICT_KO.get(r['verdict'], r['verdict'])} | "
        f"{r['rounds']} | {r['derived_spans']} | {r['unstable_spans']} | {', '.join(r['unchecked']) or '-'} |"
        for i, r in enumerate(result.standin))
    return ("### 🔍 대역 검사\n"
            "실패 로그를 대역 값(범례 속성만 같은 가짜 값)으로 다시 돌려, 진짜 값에 따라 바뀐 구간을 가렸습니다. "
            "대역 값은 외부로 나가지 않았습니다.\n\n"
            "| 로그 | 판정 | 대역 실행 | 가린 파생 구간 | 잡음 구간 | 검사 못 한 값 |\n|---|---|---|---|---|---|\n"
            f"{rows}\n\n"
            "> 정해진 횟수의 실행에서 **관측된** 차이만 가립니다. 놓친 누출이 없다는 보장은 아닙니다. "
            "출력이 진짜와 같을 확률이 p 인 누출은 k 번 모두 같게 나와 p^k 확률로 놓칩니다.")


@dataclass
class PRInfo:
    branch: str
    url: str | None
    number: int | None
    body: str


@dataclass
class PRBundle:
    """PR 로 올릴 내용 묶음. 복구 단계(LLM · 샌드박스, GitHub 토큰 없음)가 만들고,
    PR 단계(GitHub 토큰 있음, LLM 키 없음)가 읽어서 올린다."""

    title: str
    body: str
    branch: str
    session: str
    changes: dict[str, str]          # 경로 → 수정 후 내용
    draft: bool = False
    labels: list[str] = field(default_factory=lambda: [PR_LABEL])

    def save(self, directory: str | Path) -> None:
        d = Path(directory)
        d.mkdir(parents=True, exist_ok=True)
        (d / "bundle.json").write_text(json.dumps(
            {"title": self.title, "branch": self.branch, "session": self.session, "changes": self.changes,
             "draft": self.draft, "labels": self.labels},
            ensure_ascii=False, indent=2), encoding="utf-8")
        (d / "body.md").write_text(self.body, encoding="utf-8")

    @classmethod
    def load(cls, directory: str | Path) -> PRBundle:
        d = Path(directory)
        meta = json.loads((d / "bundle.json").read_text(encoding="utf-8"))
        return cls(meta["title"], (d / "body.md").read_text(encoding="utf-8"), meta["branch"],
                   meta["session"], meta["changes"], bool(meta.get("draft", False)),
                   list(meta.get("labels", [PR_LABEL])))


def build_bundle(result: RepairResult, test_command: str, masker: Masker | None = None,
                 ci_run_url: str | None = None) -> PRBundle:
    if not result.fixed:
        raise ValueError("검증을 통과한 패치만 PR 로 올릴 수 있습니다")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    branch = f"autofix/{stamp}-{result.session_id[:6]}"
    body = render_pr_body(result, test_command, masker, ci_run_url)
    first_line = (result.final.analysis.splitlines() or ["CI 실패 자동 수정"])[0] if result.final else ""
    title = f"[autofix] {_redact(first_line, masker)[:70] or 'CI 실패 자동 수정'}"
    weak = bool(needs_extra_review(result))
    return PRBundle(title, body, branch, result.session_id,
                    {path: after for path, (_, after) in result.changes.items()},
                    draft=weak, labels=[PR_LABEL, UNVERIFIED_LABEL] if weak else [PR_LABEL])


def _git(repo: Path, *args: str, env: dict | None = None) -> str:
    p = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True,
                       env={**os.environ, **env} if env else None)
    if p.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 실패: {p.stderr.strip()}")
    return p.stdout.strip()


def _push_auth_env(token: str) -> dict:
    """토큰을 명령줄 인자나 .git/config 에 남기지 않고, 이 push 한 번에만 환경 변수로 넘긴다.
    (actions/checkout 은 persist-credentials: false 로 두어 토큰이 디스크에 남지 않게 한다)"""
    if not token:
        return {}
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
            "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}"}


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
        bundle = build_bundle(result, test_command, self.masker, ci_run_url)
        if dry_run:
            return PRInfo(bundle.branch, None, None, bundle.body)
        return self.open(bundle)

    def open(self, bundle: PRBundle) -> PRInfo:
        # 번들은 다른 단계에서 넘어온 파일이므로 경로 정책을 다시 확인한다 (방어 심층화)
        policy = PatchPolicy()
        for path in bundle.changes:
            policy.check(path)
            _check_real_path(self.repo, path, PatchPolicy(allow_new_files=True))

        _git(self.repo, "checkout", "-b", bundle.branch)
        for path, after in bundle.changes.items():
            t = self.repo / path
            t.parent.mkdir(parents=True, exist_ok=True)
            t.write_text(after, encoding="utf-8")
        _git(self.repo, "add", "--", *bundle.changes.keys())
        _git(self.repo, "-c", "user.name=secure-autofix[bot]",
             "-c", "user.email=secure-autofix@users.noreply.github.com",
             "commit", "-m", f"{bundle.title}\n\nsession: {bundle.session}")
        _git(self.repo, "push", "origin", bundle.branch, env=_push_auth_env(self.token))

        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json"}
        r = httpx.post(f"{self.api}/repos/{self.github_repo}/pulls", headers=headers, timeout=30,
                       json={"title": bundle.title, "head": bundle.branch, "base": self.base,
                             "body": bundle.body, "draft": bundle.draft})
        r.raise_for_status()
        pr = r.json()
        httpx.post(f"{self.api}/repos/{self.github_repo}/issues/{pr['number']}/labels",
                   headers=headers, json={"labels": bundle.labels}, timeout=30)
        return PRInfo(bundle.branch, pr.get("html_url"), pr.get("number"), bundle.body)
