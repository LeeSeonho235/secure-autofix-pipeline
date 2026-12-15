"""C2n · C2v: 정보를 더 내보내지 않고 토큰에 대한 오해만 줄이는 두 방식 (docs/prereg/2026-12-15-misconception.md).

- C2n: 첫 user 메시지 맨 위에 고정 교정 문구를 붙인다.
- C2v: 토큰을 코드 변수 모양(`PHONE_1`)으로 바꿔 보내고, 응답은 원래 토큰 모양으로 되돌린 뒤 기존 복원을 거친다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .masker import TOKEN_RE

NOTE = ("[Note on placeholders] Tokens like [PHONE_1_ab12cd] stand for real values that were redacted before "
        "this request was sent.\n"
        "The repository and the tests contain the real values, and the tests run against them. "
        "The tests are not broken or tampered with.\n"
        "Fix the code under test as usual. Do not hardcode, parse or invent placeholders.")

DECLARATION = "# {names}: constants defined in a fixtures module that is not shown."

_TOK = TOKEN_RE.pattern
# 1) 따옴표로 통째로 감싼 토큰  2) 앞뒤가 공백 · 줄 끝인 토큰
_QUOTED = re.compile(r"""(['"])(""" + _TOK + r""")\1""")
_STANDALONE = re.compile(r"(?<!\S)(" + _TOK + r")(?!\S)")


def _name(token: str) -> str:
    m = TOKEN_RE.fullmatch(token)
    return f"{m.group(1)}_{m.group(2)}"


@dataclass
class VarStyle:
    """한 요청(대화) 동안 이름 ↔ 원래 토큰 모양 대응을 기억한다."""
    original: dict[str, str] = field(default_factory=dict)   # 이름 → 되돌릴 모양 ("'[PHONE_1_..]'" 또는 토큰)

    def to_vars(self, text: str, taken: str) -> str:
        """taken: 충돌 확인용 전체 글 (이름이 이미 다른 뜻으로 쓰였는지)."""

        def ok(token: str) -> bool:
            name = _name(token)
            if name in self.original:
                return True
            return re.search(r"\b" + re.escape(name) + r"\b", taken) is None

        def quoted(m: re.Match[str]) -> str:
            token = m.group(2)
            if not ok(token):
                return m.group(0)
            name = _name(token)
            # 따옴표 모양을 우선 기억한다 (코드 속 문자열 리터럴을 되돌리기 위해)
            if not self.original.get(name, "").startswith(("'", '"')):
                self.original[name] = m.group(0)
            return name

        def standalone(m: re.Match[str]) -> str:
            token = m.group(1)
            if not ok(token):
                return m.group(0)
            name = _name(token)
            self.original.setdefault(name, token)
            return name

        return _STANDALONE.sub(standalone, _QUOTED.sub(quoted, text))

    def from_vars(self, text: str) -> str:
        """응답의 이름을 원래 토큰 모양으로 되돌린다. 긴 이름부터 (PHONE_10 이 PHONE_1 보다 먼저)."""
        for name in sorted(self.original, key=len, reverse=True):
            text = re.sub(r"\b" + re.escape(name) + r"\b", lambda _m, n=name: self.original[n], text)
        return text

    def declaration(self) -> str:
        return DECLARATION.format(names=", ".join(sorted(self.original, key=_sort_key))) if self.original else ""


def _sort_key(name: str) -> tuple[str, int]:
    head, _, num = name.rpartition("_")
    return head, int(num) if num.isdigit() else 0
