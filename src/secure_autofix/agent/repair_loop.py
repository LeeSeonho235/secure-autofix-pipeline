"""자율 코드 복구 루프.

  기준 테스트 실행(리포트 저장) → 실패 로그 수집 → (프록시) 마스킹 → LLM 패치 생성 → 복원
  → 후보 복사본에 적용 → Docker 샌드박스에서 테스트 → 기준 리포트와 테스트 ID 단위로 비교
  → 통과하면 종료 / 실패하면 실패 사유 + 로그를 피드백하여 재시도
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from ..masking import TokenVault
from ..masking.masker import propagate_min_len, token_entity, value_occurrences
from ..proxy.gateway import SecureGateway
from ..sandbox import Sandbox, SandboxResult
from .collector import collect_context
from .patcher import (
    PatchError,
    PatchPolicy,
    apply_edits,
    find_risky,
    parse_response,
    scratch_copy,
    unified_diff,
)
from .prompts import SYSTEM_PROMPT, build_user_prompt
from .standin import StandinCheck, failing_ids
from .verify import TestReport, Verdict, instrument_command, parse_junit, split_canary, verify

log = logging.getLogger("secure_autofix.agent")


@dataclass
class Attempt:
    number: int
    analysis: str = ""
    diff: str = ""
    error: str = ""
    sandbox: SandboxResult | None = None
    verdict: Verdict | None = None
    warnings: list[str] = field(default_factory=list)   # 경고 모드에서 통과시킨 위험 코드
    masked_entities: dict[str, int] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        """종료 코드가 아니라 검증 판정(기준 리포트와 비교)으로 결정한다."""
        return bool(self.verdict and self.verdict.ok)


@dataclass
class RepairResult:
    status: str                     # "fixed" | "already_passing" | "failed"
    session_id: str
    initial_log: str = ""
    attempts: list[Attempt] = field(default_factory=list)
    changes: dict[str, tuple[str, str]] = field(default_factory=dict)
    baseline_report: TestReport | None = None
    verification_mode: str = "structured"   # "structured" | "exit_code_only"
    standin: list[dict] = field(default_factory=list)   # 대역 검사 보고 (로그마다 하나, 값은 없음)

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
                 max_attempts: int = 3, policy: PatchPolicy | None = None, test_timeout: int | None = None,
                 standin: StandinCheck | None = None):
        self.gateway = gateway
        self.sandbox = sandbox
        self.test_command = test_command
        self.max_attempts = max_attempts
        self.policy = policy or PatchPolicy()
        self.test_timeout = test_timeout
        # 대역 검사(선택): 실패 로그에서 진짜 값에 따라 바뀌는 구간을 가린다 (docs/prereg/2026-12-15-standin-check.md)
        self.standin = standin

    def _runner(self, command: str, canary: str | None):
        """대역 검사용 실행 함수: 같은 명령 · 같은 카나리로 돌리고, 카나리를 지운 출력과 실패 목록을 돌려준다."""
        def run(workdir: Path):
            res = self.sandbox.run(workdir, command, canary=canary)
            report, _ = split_canary(parse_junit(res.reports.get("junit.xml")), canary)
            return scrub(res.output, canary), failing_ids(report), res.exit_code
        return run

    def _check_log(self, workdir: Path, output: str, report: TestReport | None, exit_code: int,
                   command: str, canary: str | None, vault: TokenVault, result: RepairResult) -> str:
        if self.standin is None:
            return output
        checked = self.standin.check(workdir, output, failing_ids(report), exit_code,
                                     self._runner(command, canary), vault, self.gateway.masker,
                                     real_results=report.results if report is not None else None)
        result.standin.append(checked.report.to_dict())
        log.info("대역 검사: %s (대역 %d번, 파생 구간 %d, 잡음 구간 %d)", checked.report.verdict,
                 checked.report.rounds, checked.report.derived_spans, checked.report.unstable_spans)
        return checked.text

    def run(self, repo: Path, failure_log: str | None = None) -> RepairResult:
        repo = Path(repo).resolve()
        session = uuid.uuid4().hex[:12]
        vault = TokenVault()  # 한 복구 세션 동안 같은 토큰 매핑을 유지
        # 테스트 하나당 시간 제한. 기본은 샌드박스 전체 제한의 1/10 (2~30초):
        # 무한 루프 테스트가 여러 개여도 전체 시간 안에 모두 '실패' 로 기록되어 리포트가 남도록
        sandbox_timeout = int(getattr(self.sandbox, "timeout_s", 300))
        per_test = self.test_timeout or max(2, min(30, sandbox_timeout // 10))
        command = instrument_command(self.test_command, test_timeout=per_test)

        # --failure-log 를 받았더라도 비교 기준이 필요하므로 기준 테스트는 항상 한 번 실행한다
        log.info("기준 테스트 실행 중...")
        base_canary = secrets.token_hex(6)
        baseline = self.sandbox.run(repo, command, canary=base_canary)
        base_report, base_canary_status = split_canary(parse_junit(baseline.reports.get("junit.xml")),
                                                       base_canary)
        if base_report is not None and base_canary_status != "failed":
            # 카나리가 기준에서도 실패하지 않으면(-x 로 중단, -k 필터 등) 비교를 믿을 수 없다
            log.warning("기준 실행에서 검증용 테스트가 동작하지 않아 구조화 검증을 쓰지 않습니다")
            base_report = None
        base_output = scrub(baseline.output, base_canary)
        base_failing = base_report is not None and (base_report.failed + base_report.errors) > 0
        if base_report is not None and not base_failing:
            return RepairResult("already_passing", session, base_output, baseline_report=base_report)
        if base_report is None and baseline.exit_code == 0:
            return RepairResult("already_passing", session, base_output)
        failure_log = failure_log or base_output

        result = RepairResult("failed", session, failure_log, baseline_report=base_report,
                              verification_mode="structured" if base_report else "exit_code_only")
        if base_report is None:
            log.warning("테스트 리포트(JUnit)를 얻지 못해 종료 코드만으로 검증합니다 (구조화 검증 불가)")
        ctx = collect_context(repo, failure_log)
        if self.standin is not None:
            if failure_log is not base_output:
                log.info("대역 검사는 샌드박스에서 직접 만든 실패 로그로만 할 수 있어, 받은 실패 로그 대신 그것을 씁니다")
            # 프롬프트에 나갈 값을 vault 에 먼저 등록해 대역 대상으로 삼는다 (같은 값 → 같은 토큰이라 결과는 같다)
            self.gateway.masker.mask(build_user_prompt(ctx, self.test_command), vault)
            ctx.failure_log = self._check_log(repo, base_output, base_report, baseline.exit_code,
                                              command, base_canary, vault, result)
            result.initial_log = ctx.failure_log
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
                attempt.error = f"LLM 호출 실패: {describe_llm_error(e)}"
                log.warning("시도 %d: %s", n, attempt.error)
                history.append({"attempt": n, "diff": "", "error": attempt.error})
                continue
            attempt.masked_entities = resp.entity_counts
            parsed = parse_response(resp.text)
            attempt.analysis = parsed.analysis

            candidate = scratch_copy(repo)
            try:
                changes = apply_edits(candidate, parsed.edits, self.policy)
                if introduced := introduced_secrets(changes, vault):
                    # LLM 이 토큰을 코드에 그대로 넣으면 복원 단계에서 원래 개인정보가 코드에 하드코딩된다
                    # (2026-12-12 Haiku 평가에서 실제로 1번 나옴). 값 · 토큰은 오류 메시지에 넣지 않는다.
                    raise PatchError(f"패치가 가려진 값을 코드에 직접 넣었습니다({', '.join(introduced)}). "
                                     "특정 테스트 값을 하드코딩하지 말고 일반적인 규칙으로 고치세요")
                attempt.diff = unified_diff(changes)
                attempt.warnings = find_risky(changes)
            except PatchError as e:
                attempt.error = f"패치 적용 실패: {e}"
                history.append({"attempt": n, "diff": "", "error": attempt.error})
                shutil.rmtree(candidate.parent, ignore_errors=True)
                continue

            log.info("시도 %d: 샌드박스에서 테스트 실행", n)
            canary = secrets.token_hex(6) if base_report is not None else None
            attempt.sandbox = self.sandbox.run(candidate, command, canary=canary)
            attempt.sandbox.output = scrub(attempt.sandbox.output, canary)
            attempt.verdict = verify(base_report, attempt.sandbox.reports.get("junit.xml"),
                                     attempt.sandbox.exit_code, canary)
            if not attempt.passed and self.standin is not None:
                # 재시도 프롬프트에 들어갈 패치 후 실패 로그도 같은 검사를 한다
                attempt.sandbox.output = self._check_log(candidate, attempt.sandbox.output, attempt.verdict.report,
                                                         attempt.sandbox.exit_code, command, canary, vault, result)
            shutil.rmtree(candidate.parent, ignore_errors=True)

            if attempt.passed:
                result.status = "fixed"
                result.changes = changes
                log.info("시도 %d: 검증 통과 (%s)", n, attempt.verdict.mode_label)
                return result

            reasons = "\n".join(f"- {r}" for r in attempt.verdict.reasons)
            attempt.error = f"검증 실패 사유:\n{reasons}\n\n테스트 출력:\n{attempt.sandbox.tail(4000)}"
            history.append({"attempt": n, "diff": attempt.diff, "error": attempt.error})
            log.info("시도 %d: 검증 실패 (%s) → 재시도", n, "; ".join(attempt.verdict.reasons)[:200])

        return result


_SECRETISH = re.compile(r"(?i)(bearer\s+|basic\s+|x-api-key[:=]\s*)\S+|\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{8,}\S*")


def _redact_secrets(text: str) -> str:
    """오류 메시지에 섞일 수 있는 키 · 토큰을 지운다 (로그 · 결과 파일 · 아티팩트로 새지 않게)."""
    for env in ("LLM_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "GITHUB_TOKEN"):
        v = os.getenv(env, "").strip()
        if len(v) >= 8:
            text = text.replace(v, "<redacted>")
    return _SECRETISH.sub(lambda m: (m.group(1) or "") + "<redacted>", text)


def introduced_secrets(changes: dict[str, tuple[str, str]], vault: TokenVault) -> list[str]:
    """패치로 새로 생긴 원래 값(마스킹됐던 값)의 엔티티 종류. 원래 파일에 이미 있던 값은 세지 않는다."""
    found: list[str] = []
    for token, value in vault.tokens.items():
        entity = token_entity(token)                          # [CARD_1_ab12cd] → CARD
        if len(value) >= 6:
            def count(text: str, v: str = value) -> int:
                return text.count(v)
        elif len(value) >= propagate_min_len(entity):         # 짧은 이름: 낱말로 나온 횟수만 센다
            def count(text: str, v: str = value, e: str = entity) -> int:
                return len(value_occurrences(text, v, e))
        else:
            continue
        for before, after in changes.values():
            if count(after) > count(before):
                found.append(entity)
                break
    return sorted(set(found))


def describe_llm_error(e: Exception) -> str:
    """원인을 알 수 있게 상태 코드와 서버의 오류 메시지를 남긴다. 키 · 토큰은 절대 포함하지 않는다."""
    if isinstance(e, httpx.LocalProtocolError) and "header" in str(e).lower():
        # httpx 는 이 오류 메시지에 헤더 값(= API 키)을 그대로 넣는다 → 메시지를 쓰지 않는다
        return "API 키 형식 오류 (키에 공백 · 줄바꿈 · 따옴표 · 한글 등 헤더에 쓸 수 없는 문자가 있음)"
    if isinstance(e, httpx.HTTPStatusError):
        msg = ""
        try:
            body = e.response.json()
            err = body.get("error") if isinstance(body, dict) else None
            msg = (err.get("message") if isinstance(err, dict) else err) or body.get("message", "")
        except (ValueError, AttributeError):
            msg = e.response.text
        return _redact_secrets(f"HTTP {e.response.status_code} {str(msg or '').strip()[:200]}".strip())
    return _redact_secrets(f"{type(e).__name__} {str(e)[:200]}".strip())


_SECTION = re.compile(r"^(_{3,} .+ _{3,}|={3,}.*)$")
_PROGRESS = re.compile(r"^(.*?)([.FEsxX])(\s+\[\s*\d+%\])$")
_COUNT = re.compile(r"\b(\d+) (failed|passed)\b")


def scrub(output: str, canary: str | None) -> str:
    """테스트 출력에서 카나리 흔적을 지운다. LLM 프롬프트 · PR 본문 · 로그로 새어 나가지 않게.

    이름(hex)이 들어간 줄만 지우면 실패 본문(`assert 0`)과 개수(`2 failed`)가 남아서, LLM 이 보이지 않는
    테스트를 의심하게 된다(실제로 2026-12-12 평가에서 확인). 그래서 카나리의 실패 구역 전체를 지우고,
    진행 표시의 마지막 글자와 요약 개수도 하나 줄인다(카나리는 trylast 로 항상 마지막에 실행된다)."""
    if not canary:
        return output
    lines = output.splitlines()
    canary_failed = any(canary in ln and ln.startswith(("FAILED", "ERROR")) for ln in lines)
    ran = any(canary in ln for ln in lines)
    out: list[str] = []
    skip = False
    for ln in lines:
        if canary in ln:
            if _SECTION.match(ln) and not ln.startswith("="):
                skip = True   # 카나리의 실패 구역 시작
            continue
        if skip:
            if _SECTION.match(ln):
                skip = False
            else:
                continue
        out.append(ln)
    # 진행 표시(.FF  [100%])의 마지막 글자 = 카나리
    for i in range(len(out) - 1, -1, -1):
        m = _PROGRESS.match(out[i])
        if m:
            if ran:
                out[i] = (m.group(1) + m.group(3)) if m.group(1) else ""
            break
    # 마지막 요약 줄의 개수에서 카나리 하나를 뺀다
    for i in range(len(out) - 1, -1, -1):
        if _COUNT.search(out[i]):
            kind = "failed" if canary_failed else "passed"

            def dec(m: re.Match[str], kind: str = kind) -> str:
                n = int(m.group(1)) - (m.group(2) == kind)
                return f"{n} {m.group(2)}"
            out[i] = _COUNT.sub(dec, out[i]).replace("0 failed, ", "")
            break
    # 카나리만 실패했으면 비어 버린 FAILURES 머리줄도 지운다
    cleaned: list[str] = []
    for i, ln in enumerate(out):
        if ln.startswith("=") and (" FAILURES " in ln or " short test summary info " in ln):
            rest = next((x for x in out[i + 1:] if x.strip()), "")
            if not rest or rest.startswith("=") or _COUNT.search(rest) and not rest.startswith(("FAILED", "ERROR")):
                continue
        cleaned.append(ln)
    text = "\n".join(cleaned)
    return text + ("\n" if output.endswith("\n") else "")


def apply_result(repo: Path, result: RepairResult) -> None:
    """검증된 변경을 실제 작업 트리에 쓴다 (PR 생성 직전에만 호출)."""
    for path, (_, after) in result.changes.items():
        t = Path(repo) / path
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text(after, encoding="utf-8")
