from rrn_gender import is_male


def test_case_1():
    assert is_male("900101-1000000")


def test_case_2():
    assert not is_male("8805152100000")
