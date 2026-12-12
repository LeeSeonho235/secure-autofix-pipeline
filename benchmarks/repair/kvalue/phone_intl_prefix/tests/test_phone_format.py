from phone_format import normalize_phone


def test_domestic_number():
    assert normalize_phone("01023456789") == "010-2345-6789"


def test_number_from_overseas_signup_form():
    assert normalize_phone("+82-10-3456-7890") == "010-3456-7890"
