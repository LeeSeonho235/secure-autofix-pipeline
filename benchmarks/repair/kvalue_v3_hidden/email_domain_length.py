import pytest

import subject


def _domain(size):
    # Four 60-character labels, five dots, the variable label and "test".
    return ("a" * 60 + ".") * 4 + "b" * (size - 249) + ".test"


def test_address_at_254_octets():
    assert subject.check("x@" + _domain(252)) is None


def test_domain_at_253_exceeds_only_total_limit():
    with pytest.raises(subject.EmailSyntaxError) as error:
        subject.check("xyz@" + _domain(253))
    assert str(error.value) == "The email address is too long (3 characters too many)."


def test_domain_one_over_limit():
    with pytest.raises(subject.EmailSyntaxError) as error:
        subject.check("x@" + _domain(254))
    assert str(error.value) == "The email address is too long after the @-sign (1 character too many)."


def test_domain_two_over_limit_takes_precedence():
    with pytest.raises(subject.EmailSyntaxError) as error:
        subject.check("x@" + _domain(255))
    assert str(error.value) == "The email address is too long after the @-sign (2 characters too many)."


def test_label_error_for_short_domain():
    with pytest.raises(subject.EmailSyntaxError) as error:
        subject.check("x@" + "z" * 64 + ".test")
    assert str(error.value) == (
        "After the @-sign, periods cannot be separated by so many characters (1 character too many)."
    )
