"""PII / 시크릿 탐지기.

탐지기는 모두 `Detector` 프로토콜을 따르며, 텍스트를 받아 `Span` 목록을 돌려준다.
- RegexDetector : 형식이 정해진 값 (전화번호, 이메일, API 키, 토큰, 주민번호 등)
- KeyValueSecretDetector : `password = "..."` 처럼 키 이름으로 시크릿을 추정
- KoreanNameContextDetector : "담당자: 홍길동" 같은 문맥 기반 한국어 이름 탐지
- NERDetector : HuggingFace NER 모델 (선택, `pip install .[ner]`)
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    entity: str  # 예: PHONE, EMAIL, API_KEY
    value: str
    score: float = 1.0
    source: str = "regex"

    @property
    def length(self) -> int:
        return self.end - self.start


class Detector(Protocol):
    name: str

    def detect(self, text: str) -> list[Span]: ...


# ---------------------------------------------------------------------------
# 정규식 기반 탐지
# ---------------------------------------------------------------------------


def _luhn_ok(number: str) -> bool:
    digits = [int(c) for c in number if c.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    checksum = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        checksum += d
    return checksum % 10 == 0


def _rrn_ok(value: str) -> bool:
    """주민등록번호 형식 검증 (생년월일 범위만 확인, 체크섬은 2020년 이후 폐지되어 생략)."""
    digits = re.sub(r"\D", "", value)
    month, day = int(digits[2:4]), int(digits[4:6])
    return 1 <= month <= 12 and 1 <= day <= 31


@dataclass
class Pattern:
    entity: str
    regex: re.Pattern[str]
    group: int = 0
    validator: callable | None = None  # type: ignore[valid-type]
    score: float = 1.0


# 우선순위: 더 구체적인(시크릿) 패턴이 먼저 온다. 겹치는 경우 masker 가 점수/길이로 정리한다.
DEFAULT_PATTERNS: list[Pattern] = [
    Pattern("PRIVATE_KEY", re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z ]*PRIVATE KEY-----")),
    Pattern("AWS_ACCESS_KEY", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    Pattern("GITHUB_TOKEN", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{22,255})\b")),
    Pattern("API_KEY", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_\-]{20,}\b")),
    Pattern("SLACK_TOKEN", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    Pattern("GOOGLE_API_KEY", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    Pattern("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    Pattern("DB_URL", re.compile(
        r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqp)://[^\s:@/]+:[^\s@/]+@[^\s\"']+")),
    Pattern("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    Pattern("RRN", re.compile(r"(?<!\d)\d{6}-?[1-4]\d{6}(?!\d)"), validator=_rrn_ok),
    Pattern("CARD", re.compile(r"(?<!\d)(?:\d{4}[- ]?){3}\d{1,4}(?!\d)"), validator=_luhn_ok),
    Pattern("PHONE", re.compile(
        r"(?<![\d-])(?:\+82[- ]?|0)1[016789][- .]?\d{3,4}[- .]?\d{4}(?![\d-])")),
    Pattern("PHONE", re.compile(r"(?<![\d-])0(?:2|[3-6][1-5])[- .]?\d{3,4}[- .]?\d{4}(?![\d-])"), score=0.9),
    Pattern("IP", re.compile(
        r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"), score=0.8),
]


class RegexDetector:
    name = "regex"

    def __init__(self, patterns: Iterable[Pattern] | None = None,
                 ip_allowlist: Iterable[str] = ("127.0.0.1", "0.0.0.0", "255.255.255.255")):
        self.patterns = list(patterns) if patterns is not None else list(DEFAULT_PATTERNS)
        self.ip_allowlist = set(ip_allowlist)

    def detect(self, text: str) -> list[Span]:
        spans: list[Span] = []
        for p in self.patterns:
            for m in p.regex.finditer(text):
                value = m.group(p.group)
                if p.validator and not p.validator(value):
                    continue
                if p.entity == "IP" and value in self.ip_allowlist:
                    continue
                spans.append(Span(m.start(p.group), m.end(p.group), p.entity, value, p.score, self.name))
        return spans


# ---------------------------------------------------------------------------
# 키 이름 기반 시크릿 탐지 (password=..., token: ...)
# ---------------------------------------------------------------------------


def shannon_entropy(s: str) -> float:
    if not s:
        return 0.0
    freq = {c: s.count(c) for c in set(s)}
    return -sum((n / len(s)) * math.log2(n / len(s)) for n in freq.values())


_KV_SECRET = re.compile(
    r"""(?ix)
    (?P<key>[A-Za-z0-9_.\-]*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential)[A-Za-z0-9_.\-]*)
    \s*["']?\s*(?:=|:|=>)\s*
    (?P<q>["']?)(?P<value>[^\s"'`,;)]{6,})(?P=q)
    """
)

# 코드에서 흔히 등장하지만 시크릿이 아닌 값 (환경변수 참조, 플레이스홀더 등)
_NON_SECRET_VALUE = re.compile(
    r"""(?ix)^(
        os\.environ.* | os\.getenv.* | getenv.* | process\.env.* | env\(.* |
        \$\{?[A-Z_]+\}? | <[^>]+> | \[[A-Z_]+_\d+\] |
        none | null | true | false | changeme | example | xxx+ | \*+ |
        self\..* | settings\..* | config\..*
    )$"""
)


class KeyValueSecretDetector:
    name = "kv_secret"

    def __init__(self, min_entropy: float = 2.5):
        self.min_entropy = min_entropy

    def detect(self, text: str) -> list[Span]:
        spans = []
        for m in _KV_SECRET.finditer(text):
            value = m.group("value")
            if _NON_SECRET_VALUE.match(value):
                continue
            # 함수 호출/속성 접근처럼 보이는 값은 코드이므로 제외
            if re.match(r"^[A-Za-z_][\w.]*\(", value) or re.fullmatch(r"[a-z_][a-z0-9_]*", value):
                continue
            if shannon_entropy(value) < self.min_entropy:
                continue
            spans.append(Span(m.start("value"), m.end("value"), "SECRET", value, 0.85, self.name))
        return spans


# ---------------------------------------------------------------------------
# 한국어 이름 (문맥 기반)
# ---------------------------------------------------------------------------

_KO_NAME_CONTEXT = re.compile(
    r"(?:이름|성명|담당자|작성자|요청자|고객명|고객|사용자|관리자|user|author|owner|name|maintainer)"
    r"\s*[:：=]?\s*[\"']?(?P<name>[가-힣]{2,3})(?=[\s\"',.)<>(]|님|씨|$)",
    re.IGNORECASE,
)
_KO_NAME_SUFFIX = re.compile(r"(?<![가-힣])(?P<name>[가-힣]{2,3})(?=\s?(?:님|씨))")

# 흔한 성씨로 시작하는 경우만 채택해 오탐을 줄인다
_KO_SURNAMES = set(
    "김이박최정강조윤장임한오서신권황안송류전홍고문양손배백허유남심노하곽성차주우구민진나지엄채원천방공현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예봉경사부황보남궁제갈선우독고"
)
_KO_STOPWORDS = {
    "고객님", "사용자", "관리자", "담당자", "작성자", "여러분", "선생님", "회원님",
    # "~님/~씨" 앞에 오는 일반 명사 (이름 아님)
    "고객", "회원", "손님", "선생", "교수", "사장", "부장", "과장", "차장", "팀장", "기사", "환자",
    "학생", "이용자", "구매자", "판매자", "신청자", "수신자", "발신자", "작가",
}


class KoreanNameContextDetector:
    name = "ko_name"

    def detect(self, text: str) -> list[Span]:
        spans = []
        for rx, score in ((_KO_NAME_CONTEXT, 0.9), (_KO_NAME_SUFFIX, 0.7)):
            for m in rx.finditer(text):
                name = m.group("name")
                if name in _KO_STOPWORDS or name[0] not in _KO_SURNAMES:
                    continue
                spans.append(Span(m.start("name"), m.end("name"), "NAME", name, score, self.name))
        return spans


# ---------------------------------------------------------------------------
# NER 모델 (선택)
# ---------------------------------------------------------------------------

_NER_LABEL_MAP = {
    "PER": "NAME", "PERSON": "NAME", "PS": "NAME",
    "ORG": "ORG", "OG": "ORG",
    "LOC": "LOCATION", "LC": "LOCATION", "GPE": "LOCATION",
}


class NERDetector:
    """HuggingFace token-classification 파이프라인 래퍼.

    기본 모델은 영어 NER(dslim/bert-base-NER)이며, 한국어 NER 모델로 교체할 수 있다.
    (예: KLUE NER 데이터로 파인튜닝한 모델 → 라벨 PS/OG/LC 는 위 매핑으로 처리)
    """

    name = "ner"

    def __init__(self, model: str = "dslim/bert-base-NER", min_score: float = 0.85,
                 entities: Iterable[str] = ("NAME",), pipeline=None):
        self.model_name = model
        self.min_score = min_score
        self.entities = set(entities)
        self._pipe = pipeline

    def _pipeline(self):
        if self._pipe is None:
            try:
                from transformers import pipeline  # type: ignore
            except ImportError as e:  # pragma: no cover
                raise RuntimeError("NER 탐지에는 `pip install secure-autofix[ner]` 가 필요합니다") from e
            self._pipe = pipeline("token-classification", model=self.model_name,
                                  aggregation_strategy="simple")
        return self._pipe

    def detect(self, text: str) -> list[Span]:
        spans = []
        for ent in self._pipeline()(text):
            label = _NER_LABEL_MAP.get(ent["entity_group"].split("-")[-1], ent["entity_group"])
            if label not in self.entities or float(ent["score"]) < self.min_score:
                continue
            start, end = int(ent["start"]), int(ent["end"])
            value = text[start:end]
            if len(value.strip()) < 2:
                continue
            spans.append(Span(start, end, label, value, float(ent["score"]), self.name))
        return spans


def default_detectors(use_ner: bool = False, ner_model: str | None = None) -> list[Detector]:
    dets: list[Detector] = [RegexDetector(), KeyValueSecretDetector(), KoreanNameContextDetector()]
    if use_ner:
        dets.append(NERDetector(model=ner_model) if ner_model else NERDetector())
    return dets
