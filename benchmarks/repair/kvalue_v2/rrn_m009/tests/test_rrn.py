import pytest  # noqa: F401

import stdnum.kr.rrn as rrn
from stdnum.exceptions import *  # noqa: F401,F403


def test_case_1():
    assert rrn.validate('971013-9019902') == '9710139019902'


def test_case_2():
    with pytest.raises(InvalidChecksum):
        rrn.validate('971013-9019903')


def test_case_3():
    with pytest.raises(InvalidLength):
        rrn.validate('971013901990')


def test_case_4():
    with pytest.raises(InvalidLength):
        rrn.validate('971013-901990')


def test_case_5():
    with pytest.raises(InvalidLength):
        rrn.validate('97101390199020')


def test_case_6():
    with pytest.raises(InvalidLength):
        rrn.validate('971013-90199020')


def test_case_7():
    with pytest.raises(InvalidFormat):
        rrn.validate('acvbnmkjh')


def test_case_8():
    assert rrn.validate('9710131019901') == '9710131019901'


def test_case_9():
    assert rrn.validate('9710139019902') == '9710139019902'


def test_case_10():
    assert rrn.validate('971013-9019902') == '9710139019902'


def test_case_11():
    assert rrn.validate('9710139019902', allow_future=False) == '9710139019902'


def test_case_12():
    with pytest.raises(InvalidChecksum):
        rrn.validate('971013-9019903')


def test_case_13():
    with pytest.raises(InvalidComponent):
        rrn.validate('971310-9019908')


def test_case_14():
    assert rrn.validate('991231-4019906') == '9912314019906'


def test_case_15():
    with pytest.raises(InvalidComponent):
        rrn.validate('991231-4019906', allow_future=False)


def test_case_16():
    with pytest.raises(InvalidComponent):
        rrn.validate('971013-9999904')


def test_case_17():
    assert rrn.is_valid('880411-2238459')


def test_case_18():
    assert rrn.is_valid('760406-1679592')


def test_case_19():
    assert rrn.is_valid('861121-1967921')


def test_case_20():
    assert rrn.is_valid('751121-1356129')


def test_case_21():
    assert rrn.is_valid('970510-1931536')


def test_case_22():
    assert rrn.is_valid('771228-2514165')


def test_case_23():
    assert rrn.is_valid('931112-6271351')


def test_case_24():
    assert rrn.is_valid('850618-1811204')


def test_case_25():
    assert rrn.is_valid('870316-1692085')


def test_case_26():
    assert rrn.is_valid('750313-1852815')


def test_case_27():
    assert rrn.is_valid('940624-5149547')


def test_case_28():
    assert rrn.is_valid('751129-1803993')


def test_case_29():
    assert rrn.is_valid('860719-1668646')


def test_case_30():
    assert rrn.is_valid('910723-2859903')


def test_case_31():
    assert rrn.is_valid('881219-5460537')


def test_case_32():
    assert rrn.is_valid('741213-6670511')


def test_case_33():
    assert rrn.is_valid('810819-6901483')


def test_case_34():
    assert rrn.is_valid('930315-2140281')


def test_case_35():
    assert rrn.is_valid('861012-2690172')


def test_case_36():
    assert rrn.is_valid('900417-2806195')


def test_case_37():
    assert rrn.format('9710139019902') == '971013-9019902'


def test_case_38():
    assert rrn.format('971013-9019902') == '971013-9019902'


def test_case_39():
    assert rrn.compact('971013-9019902') == '9710139019902'


def test_case_40():
    assert rrn.compact('9710139-019902') == '9710139019902'


def test_case_41():
    assert rrn.compact('971013901990') == '971013901990'


def test_case_42():
    assert rrn.format('123')  # don't change invalid numbers == '123'
