import pytest

import subject


def test_multiple_maximum_labels_are_independent():
    address = "box@" + "a" * 63 + "." + "b" * 63 + ".test"
    assert subject.EmailValidator()(address) is None


def test_oversized_middle_label_is_rejected():
    with pytest.raises(subject.ValidationError):
        subject.EmailValidator()("box@mx." + "b" * 64 + ".test")


def test_final_label_at_limit():
    assert subject.EmailValidator()("box@example." + "x" * 63) is None


def test_final_label_above_limit():
    with pytest.raises(subject.ValidationError):
        subject.EmailValidator()("box@example." + "x" * 64)


def test_trailing_hyphen_in_non_final_label():
    with pytest.raises(subject.ValidationError):
        subject.EmailValidator()("box@relay-.example.test")
