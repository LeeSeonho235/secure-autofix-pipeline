from app import render

CUSTOMER = {"email": "gildong.hong@example.com"}  # pii-ok 가짜 예시


def test_case():
    assert render(CUSTOMER["email"]) == "<expected>"
