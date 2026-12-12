from bank_account import valid_account


def test_case_1():
    account = "123456-78-901234"
    assert valid_account("국민", account)


def test_case_2():
    account = "110-345-678901"
    assert valid_account("신한", account)
