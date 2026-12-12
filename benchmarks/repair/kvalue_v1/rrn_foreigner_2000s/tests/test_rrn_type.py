from rrn_type import registration_type


def test_case_1():
    assert registration_type("850304-2000000") == "resident"


def test_case_2():
    assert registration_type("070815-7000000") == "foreigner"
