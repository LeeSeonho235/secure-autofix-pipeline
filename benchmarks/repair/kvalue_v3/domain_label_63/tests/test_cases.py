import pytest

import subject


def test_case_1():
    value = 'a@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.test'
    with pytest.raises(subject.ValidationError):
        subject.EmailValidator()(value)


def test_case_2():
    value = 'a@aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.test'
    assert subject.EmailValidator()(value) is None


def test_case_3():
    value = 'a@example.com'
    assert subject.EmailValidator()(value) is None
