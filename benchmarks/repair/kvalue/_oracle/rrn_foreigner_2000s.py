def registration_type(rrn: str) -> str:
    g = rrn.replace("-", "")[6]
    if g in "1234":
        return "resident"
    if g in "5678":
        return "foreigner"
    raise ValueError("알 수 없는 등록번호 형식")
