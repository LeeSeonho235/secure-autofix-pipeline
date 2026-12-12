import re


def format_landline(raw: str) -> str:
    d = re.sub(r"\D", "", raw)
    area_len = 2 if d.startswith("02") else 3
    area, rest = d[:area_len], d[area_len:]
    return f"{area}-{rest[:-4]}-{rest[-4:]}"
