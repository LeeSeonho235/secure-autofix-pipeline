import subject


def test_case_1():
    value = 'name@example.com'
    assert str(subject.NameEmail(value, value)) == '"name@example.com" <name@example.com>'


def test_case_2():
    value = 'foobaR@example.com'
    assert str(subject.NameEmail("foo bar", value)) == 'foo bar <foobaR@example.com>'
