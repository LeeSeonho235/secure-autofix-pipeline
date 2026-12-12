from landline import format_landline


def test_case_1():
    assert format_landline("0312345678") == "031-234-5678"


def test_case_2():
    assert format_landline("0231234567") == "02-3123-4567"
