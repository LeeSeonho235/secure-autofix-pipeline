import pytest

from shop.discount import apply_discount, coupon_eligible


def test_apply_discount():
    assert apply_discount(10_000, 10) == 9_000


def test_zero_discount():
    assert apply_discount(10_000, 0) == 10_000


def test_invalid_discount():
    with pytest.raises(ValueError):
        apply_discount(10_000, 95)


def test_coupon_boundary():
    assert coupon_eligible(50_000)


def test_coupon_below_threshold():
    assert not coupon_eligible(49_999)
