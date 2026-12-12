"""마스킹 / 복원 엔진."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field

from .detectors import Detector, Span, default_detectors
from .vault import TokenVault

TOKEN_RE = re.compile(r"\[([A-Z][A-Z_]*?)_(\d+)_([0-9a-f]{6})\]")
# LLM 이 토큰 모양을 바꿔서(괄호 빠짐, 공백, 소문자) 되돌리지 못한 흔적. Teamproject_6 의 LEFTOVER 검사에서 가져온 아이디어
LEFTOVER_RE = re.compile(r"(?i)\[?\b[A-Z][A-Z_]*?[_ ]\d+[_ ][0-9a-f]{6}\b\]?")

# 엔티티 우선순위: 겹칠 때 더 민감/구체적인 것을 선택
ENTITY_PRIORITY = {
    "PRIVATE_KEY": 100, "AWS_ACCESS_KEY": 95, "GITHUB_TOKEN": 95, "API_KEY": 95,
    "SLACK_TOKEN": 95, "GOOGLE_API_KEY": 95, "JWT": 90, "DB_URL": 90, "BEARER": 90,
    "URL_CREDENTIAL": 90, "SECRET": 85,
    "RRN": 80, "CARD": 80, "BRN": 80, "BASIC_AUTH": 90, "PASSPORT": 80, "BANK_ACCOUNT": 75, "ADDRESS": 65,
    "EMAIL": 70, "PHONE": 70, "NAME": 60, "IP": 50,
    "ORG": 40, "LOCATION": 40,
}


@dataclass
class MaskResult:
    text: str
    spans: list[Span] = field(default_factory=list)

    @property
    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for s in self.spans:
            out[s.entity] = out.get(s.entity, 0) + 1
        return out


def nfkc_with_offsets(text: str) -> tuple[str, list[int]]:
    """NFKC 정규화 문자열과, 정규화 문자열의 각 위치가 원문 몇 번째 문자에서 왔는지의 표.
    글자 단위로 정규화하므로 한 글자가 여러 글자로 바뀌어도(㈜ → (주)) 위치가 어긋나지 않는다."""
    if unicodedata.is_normalized("NFKC", text):
        return text, []
    out: list[str] = []
    offsets: list[int] = []
    for i, ch in enumerate(text):
        n = unicodedata.normalize("NFKC", ch)
        out.append(n)
        offsets.extend([i] * len(n))
    return "".join(out), offsets


def resolve_overlaps(spans: Iterable[Span]) -> list[Span]:
    """겹치는 span 중 (우선순위, 점수, 길이) 가 높은 것을 남긴다."""
    ranked = sorted(
        spans,
        key=lambda s: (ENTITY_PRIORITY.get(s.entity, 10), s.score, s.length),
        reverse=True,
    )
    chosen: list[Span] = []
    for s in ranked:
        if all(s.end <= c.start or s.start >= c.end for c in chosen):
            chosen.append(s)
    return sorted(chosen, key=lambda s: s.start)


class Masker:
    def __init__(self, detectors: list[Detector] | None = None,
                 allowlist: Iterable[str] = (), entities: Iterable[str] | None = None):
        self.detectors = detectors if detectors is not None else default_detectors()
        self.allowlist = set(allowlist)
        self.entities = set(entities) if entities else None

    def detect(self, text: str) -> list[Span]:
        # 전각 문자(＠, ０１０) 등을 NFKC 로 정규화한 사본에서 탐지하고, 원문 위치로 되돌린다
        norm, offsets = nfkc_with_offsets(text)
        spans: list[Span] = []
        for d in self.detectors:
            for s in d.detect(norm):
                if norm is text:
                    spans.append(s)
                    continue
                start, end = offsets[s.start], offsets[s.end - 1] + 1
                spans.append(Span(start, end, s.entity, text[start:end], s.score, s.source))
        spans = [
            s for s in spans
            if s.value not in self.allowlist
            and (self.entities is None or s.entity in self.entities)
            and not TOKEN_RE.fullmatch(s.value)  # 이미 마스킹된 토큰은 다시 마스킹하지 않음
        ]
        return self._propagate(text, resolve_overlaps(spans))

    @staticmethod
    def _propagate(text: str, spans: list[Span]) -> list[Span]:
        """한 곳에서 잡힌 값은 같은 글자가 나오는 다른 곳도 가린다.
        문맥 키워드로만 잡히는 값(예: 사업자번호 10자리)이 다른 줄에서는 평문으로 새는 것을 막는다."""
        known = {s.value: s for s in spans if len(s.value) >= 6}
        if not known:
            return spans
        taken = [(s.start, s.end) for s in spans]
        extra: list[Span] = []
        for value, ref in known.items():
            start = 0
            while (i := text.find(value, start)) != -1:
                j = i + len(value)
                inside_word = (i > 0 and text[i - 1].isalnum()) or (j < len(text) and text[j].isalnum())
                if not inside_word and all(j <= a or i >= b for a, b in taken):
                    extra.append(Span(i, j, ref.entity, value, ref.score, "propagate"))
                    taken.append((i, j))
                start = j
        return sorted(spans + extra, key=lambda s: s.start) if extra else spans

    def mask(self, text: str, vault: TokenVault) -> MaskResult:
        spans = self.detect(text)
        out, cursor = [], 0
        for s in spans:
            out.append(text[cursor:s.start])
            out.append(vault.tokenize(s.entity, s.value))
            cursor = s.end
        out.append(text[cursor:])
        return MaskResult("".join(out), spans)

    @staticmethod
    def unmask(text: str, vault: TokenVault) -> tuple[str, list[str]]:
        """토큰을 원본으로 복원. 반환: (복원된 텍스트, vault 에 없는 알 수 없는 토큰 목록)."""
        unknown: list[str] = []

        def repl(m: re.Match[str]) -> str:
            value = vault.lookup(m.group(0))
            if value is None:
                unknown.append(m.group(0))
                return m.group(0)
            return value

        return TOKEN_RE.sub(repl, text), unknown

    @staticmethod
    def leftover(text: str, vault: TokenVault) -> int:
        """복원 후에도 남은 '토큰처럼 생긴' 조각 수. 이 세션의 태그가 들어간 것만 센다 (값은 반환하지 않음)."""
        return sum(1 for m in LEFTOVER_RE.finditer(text) if vault.tag in m.group(0).lower())
