import re


def normalize_phone(raw: str) -> str:
    """휴대폰 번호를 화면 표시용 표준 형식으로 바꾼다."""
    digits = re.sub(r"\D", "", raw)
    if digits.startswith("82"):
        digits = "0" + digits[2:]
    return f"{digits[:3]}-{digits[3:7]}-{digits[7:]}"
