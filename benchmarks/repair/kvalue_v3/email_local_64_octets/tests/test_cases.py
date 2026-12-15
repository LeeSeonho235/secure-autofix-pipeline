import subject


def test_case_1():
    value = 'john56789.john56789.john56789.john56789.john56789.john56789.john5@example.com'
    assert not subject.email(value)


def test_case_2():
    value = 'john56789.john56789.john56789.john56789.john56789.john56789.john@example.com'
    assert subject.email(value)


def test_case_3():
    value = 'pilot@example.com'
    assert subject.email(value)
