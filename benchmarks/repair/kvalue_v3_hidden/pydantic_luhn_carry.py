import pytest

import subject


def test_odd_length_amex_fixture():
    number = "370000000000002"
    assert subject.PaymentCardNumber.validate_luhn_check_digit(number) == number


def test_doubled_four_needs_no_reduction():
    assert subject.PaymentCardNumber.validate_luhn_check_digit("42") == "42"


def test_doubled_five_needs_reduction():
    assert subject.PaymentCardNumber.validate_luhn_check_digit("59") == "59"


def test_multiple_nines_preserve_leading_zeroes():
    assert subject.PaymentCardNumber.validate_luhn_check_digit("00999995") == "00999995"


def test_unreduced_false_positive_raises():
    with pytest.raises(subject.errors.LuhnValidationError):
        subject.PaymentCardNumber.validate_luhn_check_digit("50")
