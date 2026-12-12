# 데모용 가짜 고객 데이터 (실존 인물 · 번호 아님)
import pytest

from signup.contact import contact_card, normalize_mobile

WEB_SIGNUP = {"name": "김민준", "email": "minjun.kim@example-shop.co.kr", "phone": "010-4821-7730"}
PARTNER_API = {"name": "박서연", "email": "Seoyeon.Park@example-shop.co.kr", "phone": "+82 10-5937-2214"}


def test_web_signup():
    card = contact_card(**WEB_SIGNUP)
    assert card["phone"] == "010-4821-7730"


def test_partner_api_signup():
    card = contact_card(**PARTNER_API)
    assert card["phone"] == "010-5937-2214"
    assert card["email"] == "seoyeon.park@example-shop.co.kr"


def test_rejects_landline():
    with pytest.raises(ValueError):
        normalize_mobile("02-3123-4567")
