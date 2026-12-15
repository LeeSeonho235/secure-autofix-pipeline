import pytest

import subject


def test_case_1():
    value = '4050000000000001'
    assert subject.PaymentCardNumber.validate_luhn_check_digit(value) == value


def test_case_2():
    value = '4242424242424242'
    assert subject.PaymentCardNumber.validate_luhn_check_digit(value) == value


def test_case_3():
    value = '19'
    with pytest.raises(subject.errors.LuhnValidationError):
        subject.PaymentCardNumber.validate_luhn_check_digit(value)
