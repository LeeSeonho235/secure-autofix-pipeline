LAYOUT = {"국민": (6, 2, 6), "신한": (3, 3, 6), "우리": (4, 3, 6)}


def valid_account(bank: str, account: str) -> bool:
    parts = account.split("-")
    return tuple(len(p) for p in parts) == LAYOUT[bank]
