import pytest  # noqa: F401

import stdnum.luhn as luhn
from stdnum.exceptions import *  # noqa: F401,F403


def test_case_1():
    with pytest.raises(InvalidChecksum):
        luhn.validate('7894')


def test_case_2():
    assert luhn.checksum('7894') == 6


def test_case_3():
    assert luhn.calc_check_digit('7894') == '9'


def test_case_4():
    assert luhn.validate('78949') == '78949'


def test_case_5():
    with pytest.raises(InvalidChecksum):
        luhn.validate('1234', alphabet='0123456789abcdef')


def test_case_6():
    assert luhn.checksum('1234', alphabet='0123456789abcdef') == 14


def test_case_7():
    assert luhn.checksum('4992739871') == 9


def test_case_8():
    assert luhn.checksum('490154203237518') == 0


def test_case_9():
    assert luhn.checksum('abcdefe', alphabet='abcdef') == 0


def test_case_10():
    with pytest.raises(InvalidChecksum):
        luhn.validate('4992739871')


def test_case_11():
    assert luhn.validate('490154203237518') == '490154203237518'


def test_case_12():
    assert luhn.validate('abcdefe', alphabet='abcdef') == 'abcdefe'


def test_case_13():
    assert luhn.calc_check_digit('4992739871') == '6'


def test_case_14():
    assert luhn.validate('49927398716') == '49927398716'


def test_case_15():
    assert luhn.calc_check_digit('142857') == '2'


def test_case_16():
    assert luhn.validate('1428572') == '1428572'


def test_case_17():
    assert luhn.calc_check_digit('398438246238642378648236487236482734') == '7'


def test_case_18():
    assert luhn.validate('3984382462386423786482364872364827347') == '3984382462386423786482364872364827347'
