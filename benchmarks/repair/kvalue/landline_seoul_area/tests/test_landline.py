from landline import format_landline


def test_gyeonggi_office():
    assert format_landline("0312345678") == "031-234-5678"


def test_seoul_branch():
    assert format_landline("0231234567") == "02-3123-4567"
