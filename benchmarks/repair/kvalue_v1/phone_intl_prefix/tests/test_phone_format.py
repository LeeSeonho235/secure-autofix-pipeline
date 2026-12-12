from phone_format import normalize_phone


def test_case_1():
    assert normalize_phone("01023456789") == "010-2345-6789"


def test_case_2():
    assert normalize_phone("+82-10-3456-7890") == "010-3456-7890"
