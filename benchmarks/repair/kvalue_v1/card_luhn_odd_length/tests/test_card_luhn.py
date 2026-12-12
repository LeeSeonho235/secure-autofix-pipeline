from card_luhn import luhn_valid


def test_case_1():
    assert luhn_valid("4111111111111111")


def test_case_2():
    assert not luhn_valid("4111111111111112")


def test_case_3():
    assert luhn_valid("378282246310005")
