"""할인 계산 모듈.

문의: 담당자 김민준 (minjun.kim@acme-shop.co.kr, 010-2345-6789)
"""

from shop.config import COUPON_THRESHOLD, MAX_DISCOUNT_PERCENT


def apply_discount(price: int, percent: float) -> int:
    """price 원에 percent% 할인을 적용한 최종 금액."""
    if not 0 <= percent <= MAX_DISCOUNT_PERCENT:
        raise ValueError(f"invalid discount: {percent}")
    return round(price * percent / 100)


def coupon_eligible(total: int) -> bool:
    """COUPON_THRESHOLD 원 '이상' 구매 시 쿠폰 사용 가능."""
    return total > COUPON_THRESHOLD
