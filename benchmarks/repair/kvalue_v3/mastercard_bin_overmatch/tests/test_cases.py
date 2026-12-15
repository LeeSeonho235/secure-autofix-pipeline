import subject


def test_case_1():
    value = '2200123456789019'
    assert not subject.mastercard(value)


def test_case_2():
    value = '2204987654321098'
    assert not subject.mastercard(value)


def test_case_3():
    value = '2223003122003222'
    assert subject.mastercard(value)


def test_case_4():
    value = '5555555555554444'
    assert subject.mastercard(value)


def test_case_5():
    value = '4242424242424242'
    assert not subject.mastercard(value)
