import subject


def test_case_1():
    value = 'Marketing@example.com'
    assert subject.normalize(value) == 'marketing@example.com'


def test_case_2():
    value = 'Marking@example.com'
    assert subject.normalize(value) == 'Marking@example.com'


def test_case_3():
    value = 'Sales@example.com'
    assert subject.normalize(value) == 'sales@example.com'


def test_case_4():
    value = 'Pilot@example.com'
    assert subject.normalize(value) == 'Pilot@example.com'
