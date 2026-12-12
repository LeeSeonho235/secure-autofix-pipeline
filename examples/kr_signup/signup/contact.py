"""회원 가입 연락처 정리.

가입 폼과 제휴사 API 에서 들어온 휴대폰 번호를 CRM 에 저장할 표준 형식(010-1234-5678)으로 맞춘다.
"""

import re


def normalize_mobile(raw: str) -> str:
    """휴대폰 번호를 CRM 표준 형식으로 바꾼다. 형식이 맞지 않으면 ValueError."""
    digits = re.sub(r"\D", "", raw)
    if len(digits) != 11 or not digits.startswith("01"):
        raise ValueError("휴대폰 번호 형식이 아닙니다")
    return f"{digits[:3]}-{digits[3:7]}-{digits[7:]}"


def contact_card(name: str, email: str, phone: str) -> dict:
    """CRM 에 저장할 연락처 레코드."""
    return {"name": name, "email": email.strip().lower(), "phone": normalize_mobile(phone)}
