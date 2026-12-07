"""자율 코드 복구 루프.

  실패 로그 수집 → (프록시) 마스킹 → LLM 패치 생성 → 복원 → 후보 복사본에 적용
  → Docker 샌드박스에서 테스트 → 통과하면 종료 / 실패하면 로그를 피드백하여 재시도
"""

from __future__ import annotations

import logging
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from ..masking import TokenVault
from ..proxy.gateway import SecureGateway
from ..sandbox import Sandbox, SandboxResult
from .collector import collect_context
from .patcher import (
    PatchError,
    PatchPolicy,
    apply_edits,
    parse_response,
    scratch_copy,
    unified_diff,
)
from .prompts import SYSTEM_PROMPT, build_user_prompt

log = logging.getLogger("secure_autofix.agent")


@dataclass
class Attempt:
    number: int
    analysis: str = ""
    diff: str = ""
    error: str = ""
    sandbox: SandboxResult | None = None
    masked_entities: dict[str, int] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return bool(self.sandbox and self.sandbox.passed)


@dataclass
class RepairResult:
    status: str                     # "fixed" | "already_passing" | "failed"
    session_id: str
    initial_log: str = ""
    attempts: list[Attempt] = field(default_factory=list)
    changes: dict[str, tuple[str, str]] = field(default_factory=dict)

    @property
    def fixed(self) -> bool:
        return self.status == "fixed"

    @property
    def final(self) -> Attempt | None:
        return self.attempts[-1] if self.attempts else None

    @property
    def diff(self) -> str:
        return unified_diff(self.changes) if self.changes else ""

    def masking_summary(self) -> dict[str, int]:
        total: dict[str, int] = {}
        for a in self.attempts:
            for k, v in a.masked_entities.items():
                total[k] = max(total.get(k, 0), v)
        return total


class RepairAgent:
    def __init__(self, gateway: SecureGateway, sandbox: Sandbox, test_command: str,
                 max_attempts: int = 3, policy: PatchPolicy | None = None):
        self.gateway = gateway
        self.sandbox = sandbox
        self.test_command = test_command
        self.max_attempts = max_attempts
        self.policy = policy or PatchPolicy()

    def run(self, repo: Path, failure_log: str | None = None) -> RepairResult:
        repo = Path(repo).resolve()
        session = uuid.uuid4().hex[:12]
        vault = TokenVault()  # 한 복구 세션 동안 같은 토큰 매핑을 유지

        if failure_log is None:
            log.info("기준 테스트 실행 중...")
            baseline = self.sandbox.run(repo, self.test_command)
            if baseline.passed:
                return RepairResult("already_passing", session, baseline.output)
            failure_log = baseline.output

        result = RepairResult("failed", session, failure_log)
        ctx = collect_context(repo, failure_log)
        history: list[dict] = []

        for n in range(1, self.max_attempts + 1):
            attempt = Attempt(n)
            result.attempts.append(attempt)
            log.info("시도 %d/%d: LLM 에 패치 요청 (관련 파일 %d개)", n, self.max_attempts, len(ctx.files))

            messages = [{"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": build_user_prompt(ctx, self.test_command, history)}]
            try:
                resp = self.gateway.chat(messages, vault=vault, session_id=session)
            except PermissionError as e:
                attempt.error = f"보안 게이트웨이가 전송을 차단함: {e}"
                result.status = "blocked"
                return result
            except (httpx.HTTPError, KeyError, ValueError) as e:
                # 타임아웃 · 429 · 응답 형식 오류 한 번으로 전체를 끝내지 않고 다음 시도로 넘어간다
                attempt.error = f"LLM 호출 실패: {type(e).__name__}"
                log.warning("시도 %d: %s", n, attempt.error)
                history.append({"attempt": n, "diff": "", "error": attempt.error})
                continue
            attempt.masked_entities = resp.entity_counts
            parsed = parse_response(resp.text)
            attempt.analysis = parsed.analysis

            candidate = scratch_copy(repo)
            try:
                changes = apply_edits(candidate, parsed.edits, self.policy)
                attempt.diff = unified_diff(changes)
            except PatchError as e:
                attempt.error = f"패치 적용 실패: {e}"
                history.append({"attempt": n, "diff": "", "error": attempt.error})
                shutil.rmtree(candidate.parent, ignore_errors=True)
                continue

            log.info("시도 %d: 샌드박스에서 테스트 실행", n)
            attempt.sandbox = self.sandbox.run(candidate, self.test_command)
            shutil.rmtree(candidate.parent, ignore_errors=True)

            if attempt.passed:
                result.status = "fixed"
                result.changes = changes
                log.info("시도 %d: 테스트 통과", n)
                return result

            attempt.error = attempt.sandbox.tail(4000)
            history.append({"attempt": n, "diff": attempt.diff, "error": attempt.error})
            log.info("시도 %d: 테스트 실패 → 재시도", n)

        return result


def apply_result(repo: Path, result: RepairResult) -> None:
    """검증된 변경을 실제 작업 트리에 쓴다 (PR 생성 직전에만 호출)."""
    for path, (_, after) in result.changes.items():
        t = Path(repo) / path
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text(after, encoding="utf-8")
