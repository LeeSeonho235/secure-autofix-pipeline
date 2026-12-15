import subject


def _vector(prefix, check_digit, length=16):
    # Synthetic, zero-filled vectors. The expected digit is independent of subject.
    return prefix.ljust(length - 1, "0") + check_digit


def test_immediately_below_lower_bin():
    assert not subject.mastercard(_vector("2220", "0"))


def test_first_inclusive_bin():
    assert subject.mastercard(_vector("2221", "9"))


def test_last_inclusive_bin():
    assert subject.mastercard(_vector("2720", "5"))


def test_immediately_above_upper_bin():
    assert not subject.mastercard(_vector("2721", "4"))


def test_classic_51_prefix_still_works():
    assert subject.mastercard(_vector("5100", "8"))


def test_valid_prefix_does_not_bypass_checksum():
    assert not subject.mastercard(_vector("2221", "8"))


def test_valid_checksum_does_not_bypass_length():
    assert not subject.mastercard(_vector("5400", "7", length=15))
