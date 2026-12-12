import re


def format_landline(raw: str) -> str:
    d = re.sub(r"\D", "", raw)
    area, rest = d[:3], d[3:]
    return f"{area}-{rest[:-4]}-{rest[-4:]}"
