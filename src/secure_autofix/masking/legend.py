"""C5: 토큰 범례 (placeholder legend).

토큰(`[PHONE_1_ab12cd]`)은 그대로 두고, 프롬프트 맨 위에 각 토큰의 **구조 정보**를 붙인다.
무엇을 넣고 무엇을 빼는지는 docs/legend-attributes.md (v0, 파일럿 전 고정)를 따른다.

- 원래 값의 숫자 · 글자는 넣지 않는다. 예외는 휴대폰 식별번호(010 등), 유선 지역번호, 국가코드, TLD 뿐이다.
- 유효성(검증식 · 날짜)은 넣는다. 판정 결과는 개인정보가 아니다.
- 토큰 형식 · 복원 · 남은 토큰 검사는 바꾸지 않는다.
"""

from __future__ import annotations

import datetime as _dt
import re
from collections.abc import Iterable

from .vault import TokenVault

HEADER = ("[Placeholder legend] Structural facts about the redacted values below. "
          "No original digits or characters are shown except the public prefixes noted.")

_KR_SECOND_LEVEL = {"co", "ac", "go", "or", "ne", "re", "pe", "mil", "hs", "ms", "es", "sc", "kg"}


def _shape(raw: str, keep_digits: int = 0, letters: bool = False) -> str:
    """숫자를 N(글자는 A)으로 바꾼 모양. 앞에서부터 keep_digits 개 숫자는 그대로 둔다(공개 범위)."""
    out, seen = [], 0
    for ch in raw:
        if ch.isdigit():
            seen += 1
            out.append(ch if seen <= keep_digits else "N")
        elif letters and ch.isalpha():
            out.append("A")
        else:
            out.append(ch)
    return "".join(out)


def _separators(raw: str) -> str:
    names = {"-": "'-'", " ": "space", ".": "'.'"}
    found = [names[c] for c in "- ." if c in raw]
    return ", ".join(found) if found else "none"


def luhn_ok(digits: str) -> bool:
    total = 0
    for i, c in enumerate(reversed(digits)):
        d = int(c)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return bool(digits) and total % 10 == 0


def card_brand(digits: str) -> str:
    if digits.startswith("4"):
        return "visa"
    if digits[:2] in ("34", "37"):
        return "amex"
    if len(digits) >= 4 and (51 <= int(digits[:2]) <= 55 or 2221 <= int(digits[:4]) <= 2720):
        return "mastercard"
    if len(digits) >= 4 and 3528 <= int(digits[:4]) <= 3589:
        return "jcb"
    if digits.startswith(("6011", "65")):
        return "discover"
    return "unknown"


def _phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 8:
        raise ValueError("not a phone shape")
    intl = raw.lstrip().startswith("+") or (digits.startswith("82") and len(digits) >= 11)
    national = "0" + digits[2:] if intl else digits
    if national.startswith("070"):
        kind, prefix = "internet phone", "070"
    elif national.startswith("01"):
        kind, prefix = "mobile", national[:3]
    else:
        kind, prefix = "landline", "02" if national.startswith("02") else national[:3]
    public = (2 + len(prefix) - 1) if intl else len(prefix)
    parts = [kind, f"country code +82 written: {'yes' if intl else 'no'}",
             f"{'area code' if kind == 'landline' else 'prefix'} {prefix}",
             f"separators {_separators(raw)}", f"{len(digits)} digits", f"shape {_shape(raw, public)}"]
    return "; ".join(parts)


def _rrn_birth_valid(d: str) -> bool:
    century = {"1": 1900, "2": 1900, "5": 1900, "6": 1900, "3": 2000, "4": 2000, "7": 2000, "8": 2000,
               "9": 1800, "0": 1800}[d[6]]
    try:
        _dt.date(century + int(d[:2]), int(d[2:4]), int(d[4:6]))
        return True
    except ValueError:
        return False


def _rrn(raw: str) -> str:
    d = re.sub(r"\D", "", raw)
    if len(d) != 13:
        raise ValueError("not an RRN shape")
    hyphen = "-" in raw
    kind = "foreign registration (G in 5-8)" if d[6] in "5678" else "domestic (G in 1-4)"
    # 속성 목록 v2: "legacy check digit valid" 를 뺐다. 외국인등록번호 검증식이 자료마다 달라서(11 기준 vs 13 기준)
    # 우리 판정이 대상 코드의 규칙과 어긋나면 LLM 이 없는 규칙을 지어낸다 (kvalue_v2 Haiku C5, docs/evaluation.md 4장)
    parts = [f"shape {'YYMMDD-GNNNNNN' if hyphen else 'YYMMDDGNNNNNN'} ({'with' if hyphen else 'no'} hyphen)",
             f"{len(d)} digits", f"birth date valid: {'yes' if _rrn_birth_valid(d) else 'no'}",
             f"type {kind}"]
    return "; ".join(parts)


def _card(raw: str) -> str:
    d = re.sub(r"\D", "", raw)
    if len(d) < 12:
        raise ValueError("not a card shape")
    return "; ".join([f"brand {card_brand(d)}", f"{len(d)} digits", f"shape {_shape(raw)}",
                      f"Luhn valid: {'yes' if luhn_ok(d) else 'no'}"])


def _email(raw: str) -> str:
    local, sep, domain = raw.partition("@")
    if not sep or "." not in domain:
        raise ValueError("not an email shape")
    labels = domain.split(".")
    tld = "." + ".".join(labels[-2:]) if len(labels) >= 3 and labels[-2].lower() in _KR_SECOND_LEVEL \
        else "." + labels[-1]
    specials = [c for c in "._+-" if c in local]
    return "; ".join([
        "shape local@domain", f"local part {len(local)} chars",
        f"local part special chars: {' '.join(specials) if specials else 'none'}",
        f"uppercase in local part: {'yes' if any(c.isupper() for c in local) else 'no'}",
        f"uppercase in domain: {'yes' if any(c.isupper() for c in domain) else 'no'}",
        f"TLD {tld}", f"domain levels {len(labels)}"])


def _account(raw: str) -> str:
    d = re.sub(r"\D", "", raw)
    return f"shape {_shape(raw)}; {len(d)} digits"


def _brn(raw: str) -> str:
    from .detectors import _brn_ok
    d = re.sub(r"\D", "", raw)
    if len(d) != 10:
        raise ValueError("not a BRN shape")
    return f"shape {_shape(raw)}; {len(d)} digits; check digit valid: {'yes' if _brn_ok(d) else 'no'}"


def _passport(raw: str) -> str:
    return f"shape {_shape(raw, letters=True)}; {len(raw)} chars"


_DESCRIBERS = {"PHONE": _phone, "RRN": _rrn, "CARD": _card, "EMAIL": _email,
               "BANK_ACCOUNT": _account, "PASSPORT": _passport,
               "BRN": _brn}


def _case_shape(raw: str) -> str:
    return "".join("N" if c.isdigit() else ("A" if c.isupper() else "a") if c.isalpha() else c for c in raw)


def describe_shape(entity: str, value: str) -> str:
    """C6 (구조만): 모양과 길이만. 종류 · 브랜드 · 등록 종류 · 유효성 판정은 넣지 않는다.
    휴대폰 식별번호 · 국가번호 · 지역번호처럼 속성 목록에서 공개 범위로 정한 앞자리는 모양에 그대로 둔다."""
    digits = re.sub(r"\D", "", value)
    if entity == "PHONE" and len(digits) >= 8:
        intl = value.lstrip().startswith("+") or (digits.startswith("82") and len(digits) >= 11)
        national = "0" + digits[2:] if intl else digits
        prefix = "070" if national.startswith("070") else "02" if national.startswith("02") else national[:3]
        keep = (2 + len(prefix) - 1) if intl else len(prefix)
        return f"shape {_shape(value, keep)}; {len(digits)} digits"
    if entity in ("RRN", "CARD", "BANK_ACCOUNT", "BRN") and digits:
        return f"shape {_shape(value)}; {len(digits)} digits"
    if entity in ("EMAIL", "PASSPORT"):
        return f"shape {_case_shape(value)}; {len(value)} chars"
    return f"kind {entity.lower()}; {len(value)} chars"


def describe(entity: str, value: str, level: str = "full") -> str:
    if level == "shape":
        return describe_shape(entity, value)
    fn = _DESCRIBERS.get(entity)
    if fn is not None:
        try:
            return fn(value)
        except (ValueError, IndexError, KeyError):
            pass  # 모양이 예상과 다르면 일반 속성만
    return f"kind {entity.lower()}; {len(value)} chars"


def build_legend(vault: TokenVault, tokens: Iterable[str], level: str = "full") -> str:
    """이번 요청에 나온 토큰들의 범례. 토큰이 없으면 빈 문자열."""
    lines = []
    for tok in dict.fromkeys(tokens):  # 순서 유지 + 중복 제거
        value = vault.lookup(tok)
        if value is None:
            continue
        entity = tok[1:-1].rsplit("_", 2)[0]
        lines.append(f"{tok[1:-1]}: {describe(entity, value, level)}")
    return (HEADER + "\n" + "\n".join(lines)) if lines else ""
