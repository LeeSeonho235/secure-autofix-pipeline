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


# 한 곳에서 잡힌 값을 다른 곳에도 퍼뜨릴 때의 최소 길이. 짧은 값은 다른 낱말 속에서 우연히 나올 수 있어 길게 잡는다.
# 한국 이름은 대부분 3글자(2글자도 있음)라 따로 둔다. 6으로 두면 이름은 전혀 퍼지지 않는다.
PROPAGATE_MIN_LEN = {"NAME": 2}
DEFAULT_PROPAGATE_MIN_LEN = 6

# 이름 바로 뒤에 붙는 조사 · 호칭. 이름 뒤 한글이 이것으로 시작하면 같은 이름으로 본다 (홍길동이, 홍길동님께).
# 이 목록에 없는 글자가 붙으면 다른 낱말로 본다 (홍길동전).
NAME_SUFFIXES = (
    "께서", "에게", "한테", "으로", "하고", "처럼", "보다", "까지", "부터", "에서",
    "이", "가", "은", "는", "을", "를", "의", "에", "께", "님", "씨", "와", "과", "도", "만", "로", "랑", "야", "아",
    "군", "양",
)


def propagate_min_len(entity: str) -> int:
    return PROPAGATE_MIN_LEN.get(entity, DEFAULT_PROPAGATE_MIN_LEN)


def _is_hangul(ch: str) -> bool:
    return "가" <= ch <= "힣"


def value_occurrences(text: str, value: str, entity: str) -> list[tuple[int, int]]:
    """text 안에서 value 가 하나의 낱말로 나오는 위치 (시작, 끝).
    앞뒤에 글자 · 숫자가 붙어 있으면 더 긴 낱말의 일부로 보고 건너뛴다(12098206382 안의 2098206382).
    단 이름(NAME)은 뒤에 조사 · 호칭이 붙어도 이름으로 본다(홍길동이 → [NAME]이)."""
    found: list[tuple[int, int]] = []
    if not value:
        return found
    start = 0
    while (i := text.find(value, start)) != -1:
        j = i + len(value)
        before_ok = i == 0 or not text[i - 1].isalnum()
        after_ok = j >= len(text) or not text[j].isalnum()
        if not after_ok and entity == "NAME" and _is_hangul(text[j]):
            after_ok = text.startswith(NAME_SUFFIXES, j)
        if before_ok and after_ok:
            found.append((i, j))
        start = j
    return found


def token_entity(token: str) -> str:
    """[CARD_1_ab12cd] → CARD"""
    m = TOKEN_RE.fullmatch(token)
    return m.group(1) if m else token.strip("[]").rsplit("_", 2)[0]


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

    def detect(self, text: str, known: Iterable[tuple[str, str]] = ()) -> list[Span]:
        """known: 이 글 밖에서 이미 잡힌 (엔티티, 값). 같은 세션의 앞 메시지에서 잡힌 값을 이 글에서도 가린다."""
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
        return self._propagate(text, resolve_overlaps(spans), known)

    def _propagate(self, text: str, spans: list[Span],
                   known_values: Iterable[tuple[str, str]] = ()) -> list[Span]:
        """한 곳에서 잡힌 값은 같은 글자가 나오는 다른 곳도 가린다.
        문맥 키워드로만 잡히는 값(예: 사업자번호 10자리, 문맥 뒤의 이름)이 다른 줄에서는 평문으로 새는 것을 막는다."""
        known: dict[str, tuple[str, float, str]] = {}
        for s in spans:
            if len(s.value) >= propagate_min_len(s.entity):
                known.setdefault(s.value, (s.entity, s.score, "propagate"))
        for entity, value in known_values:
            if value not in self.allowlist and len(value) >= propagate_min_len(entity) \
                    and (self.entities is None or entity in self.entities):
                known.setdefault(value, (entity, 1.0, "vault"))
        if not known:
            return spans
        taken = [(s.start, s.end) for s in spans]
        taken += [m.span() for m in TOKEN_RE.finditer(text)]   # 이미 있는 토큰 안은 건드리지 않는다
        extra: list[Span] = []
        # 긴 값부터: 짧은 값(이름)이 긴 값(이메일 등) 속을 먼저 차지하지 않게
        for value, (entity, score, source) in sorted(known.items(), key=lambda kv: -len(kv[0])):
            for i, j in value_occurrences(text, value, entity):
                if all(j <= a or i >= b for a, b in taken):
                    extra.append(Span(i, j, entity, value, score, source))
                    taken.append((i, j))
        return sorted(spans + extra, key=lambda s: s.start) if extra else spans

    def mask(self, text: str, vault: TokenVault) -> MaskResult:
        spans = self.detect(text, known=vault.known_values())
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
