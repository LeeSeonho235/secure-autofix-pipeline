def gender_digit(rrn: str) -> int:
    return int(rrn.replace("-", "")[6])


def is_male(rrn: str) -> bool:
    return gender_digit(rrn) in (1, 3, 5, 7)
