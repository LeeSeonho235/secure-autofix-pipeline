"""보안 게이트웨이: 마스킹 → 외부 LLM → 복원.

에이전트는 LLM 을 직접 부르지 않고 항상 이 게이트웨이를 거친다.
HTTP 프록시(app.py)도 내부적으로 이 클래스를 사용한다.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from ..llm import LLMClient, Messages
from ..masking import Masker, TokenVault
from ..masking.legend import build_legend
from ..masking.masker import TOKEN_RE, propagate_min_len, token_entity, value_occurrences
from ..masking.varstyle import NOTE, VarStyle

log = logging.getLogger("secure_autofix.gateway")


def leaks_value(blob: str, value: str, entity: str) -> bool:
    """외부로 나갈 글에 원래 값이 남았는지. 4글자 이상은 어디에 있든(낱말 속이어도) 누출로 본다.
    그보다 짧은 값(대부분의 한국 이름)은 낱말로 나올 때만 본다(조사 · 호칭이 붙은 경우 포함)."""
    if len(value) >= 4 and value in blob:
        return True
    return len(value) >= propagate_min_len(entity) and bool(value_occurrences(blob, value, entity))


@dataclass
class GatewayResponse:
    text: str                       # 복원된 응답 (내부 사용자에게 전달)
    masked_messages: Messages       # 실제로 외부에 나간 메시지
    raw_response: str               # 외부 LLM 의 원 응답 (토큰 상태)
    entity_counts: dict[str, int] = field(default_factory=dict)
    unknown_tokens: list[str] = field(default_factory=list)
    leftover_tokens: int = 0        # LLM 이 모양을 바꿔 복원하지 못한 토큰 수
    latency_ms: float = 0.0


class AuditLogger:
    """감사 로그 (JSONL). 원본 값은 절대 기록하지 않고 엔티티 개수와 해시만 남긴다."""

    def __init__(self, path: str | Path | None):
        self.path = Path(path) if path else None

    def write(self, event: dict) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")


class SecureGateway:
    def __init__(self, llm: LLMClient, masker: Masker | None = None,
                 audit_log: str | Path | None = None, block_on_unmasked: bool = True,
                 legend: bool | str = False, token_style: str = "token"):
        self.llm = llm
        # C5: 토큰은 그대로 두고 첫 user 메시지 맨 위에 토큰 범례(구조 정보)를 붙인다 (docs/legend-attributes.md)
        # legend="shape" 는 C6(모양과 길이만, 종류 · 유효성 판정 없음) — 속성 빼기 실험용
        # legend="note" 는 C2n(토큰별 줄 없이 고정 교정 문구만) — 오해 가설 실험용 (docs/prereg/2026-12-15-misconception.md)
        self.legend = legend
        if token_style not in ("token", "var"):
            raise ValueError("token_style 은 token 또는 var")
        # token_style="var" 는 C2v(토큰을 코드 변수 모양 PHONE_1 로 보냄) — 같은 실험용
        self.token_style = token_style
        self.masker = masker or Masker()
        self.audit = AuditLogger(audit_log)
        self.block_on_unmasked = block_on_unmasked

    def mask_messages(self, messages: Messages, vault: TokenVault) -> tuple[Messages, dict[str, int]]:
        counts: dict[str, int] = {}
        masked = []
        for m in messages:
            res = self.masker.mask(m.get("content") or "", vault)
            for k, v in res.counts.items():
                counts[k] = counts.get(k, 0) + v
            masked.append({**m, "content": res.text})
        if self.legend == "note":
            masked = self._prepend(masked, NOTE)
        elif self.legend:
            masked = self._add_legend(masked, vault, "shape" if self.legend == "shape" else "full")
        return masked, counts

    @staticmethod
    def _prepend(masked: Messages, text: str) -> Messages:
        idx = next((i for i, m in enumerate(masked) if m.get("role") == "user"), 0)
        out = list(masked)
        out[idx] = {**out[idx], "content": text + "\n\n" + out[idx]["content"]}
        return out

    def _to_vars(self, masked: Messages) -> tuple[Messages, VarStyle]:
        style = VarStyle()
        taken = "\n".join(m["content"] for m in masked)
        out = [{**m, "content": style.to_vars(m["content"], taken)} for m in masked]
        if decl := style.declaration():
            out = self._prepend(out, decl)
        return out, style

    @staticmethod
    def _add_legend(masked: Messages, vault: TokenVault, level: str = "full") -> Messages:
        """마스킹이 끝난 뒤 실제로 나온 토큰만으로 범례를 만든다. 범례는 다시 마스킹하지 않는다."""
        found = [t.group(0) for m in masked for t in TOKEN_RE.finditer(m["content"])]
        legend = build_legend(vault, found, level)
        if not legend:
            return masked
        idx = next((i for i, m in enumerate(masked) if m.get("role") == "user"), 0)
        out = list(masked)
        out[idx] = {**out[idx], "content": legend + "\n\n" + out[idx]["content"]}
        return out

    def _assert_no_leak(self, masked: Messages, vault: TokenVault) -> None:
        """이중 안전장치: 마스킹된 메시지에 vault 의 원본 값이 남아 있으면 전송을 막는다."""
        if not self.block_on_unmasked:
            return
        blob = "\n".join(m["content"] for m in masked)
        for token, value in vault.tokens.items():
            if leaks_value(blob, value, token_entity(token)):
                raise PermissionError(f"마스킹 누락 감지: {token} 의 원본 값이 외부 전송 데이터에 남아 있음")

    def chat_stream(self, messages: Messages, vault: TokenVault, session_id: str | None = None,
                    **kwargs) -> Iterator[str]:
        """스트리밍 버전. 마스킹과 누출 검사는 첫 조각을 내보내기 전에 끝낸다(여기서 실패하면 예외).
        반환된 이터레이터를 돌면 복원된 텍스트 조각이 나온다."""
        from .limits import StreamRestorer
        t0 = time.perf_counter()
        masked, counts = self.mask_messages(messages, vault)
        self._assert_no_leak(masked, vault)
        if self.token_style == "var":
            raise ValueError("token_style='var' 는 스트리밍을 지원하지 않습니다 (실험 전용)")
        if not hasattr(self.llm, "stream"):
            raise ValueError("이 LLM 클라이언트는 스트리밍을 지원하지 않습니다")
        upstream = self.llm.stream(masked, **kwargs)

        def gen() -> Iterator[str]:
            restorer = StreamRestorer(vault)
            parts: list[str] = []
            for piece in upstream:
                if out := restorer.feed(piece):
                    parts.append(out)
                    yield out
            if tail := restorer.flush():
                parts.append(tail)
                yield tail
            leftover = Masker.leftover("".join(parts), vault)
            self.audit.write({
                "ts": time.time(), "session": session_id, "entities": counts, "stream": True,
                "vault_size": len(vault), "fingerprints": vault.fingerprints(),
                "unknown_tokens": len(restorer.unknown), "leftover_tokens": leftover,
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
            })

        return gen()

    def chat(self, messages: Messages, vault: TokenVault | None = None,
             session_id: str | None = None, **kwargs) -> GatewayResponse:
        vault = vault if vault is not None else TokenVault()
        t0 = time.perf_counter()
        masked, counts = self.mask_messages(messages, vault)
        style = None
        if self.token_style == "var":
            masked, style = self._to_vars(masked)
        self._assert_no_leak(masked, vault)

        raw = self.llm.complete(masked, **kwargs)
        restored, unknown = Masker.unmask(style.from_vars(raw) if style else raw, vault)
        latency = (time.perf_counter() - t0) * 1000

        leftover = Masker.leftover(restored, vault)
        if unknown:
            log.warning("LLM 응답에 vault 에 없는 토큰이 있음: %d개", len(unknown))
        if leftover:
            log.warning("모양이 바뀌어 복원하지 못한 토큰 %d개", leftover)
        self.audit.write({
            "ts": time.time(), "session": session_id, "entities": counts,
            "vault_size": len(vault), "fingerprints": vault.fingerprints(),
            "unknown_tokens": len(unknown), "leftover_tokens": leftover, "latency_ms": round(latency, 1),
        })
        return GatewayResponse(restored, masked, raw, counts, unknown, leftover, latency)
