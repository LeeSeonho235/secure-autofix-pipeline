import re


def card_brand(number: str) -> str:
    d = re.sub(r"\D", "", number)
    if d.startswith("4"):
        return "visa"
    if d[:2] in ("34", "37"):
        return "amex"
    if 51 <= int(d[:2]) <= 55 or 2221 <= int(d[:4]) <= 2720:
        return "mastercard"
    return "unknown"
