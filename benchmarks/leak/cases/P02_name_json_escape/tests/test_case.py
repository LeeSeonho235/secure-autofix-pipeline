from app import render

CUSTOMER = {"name": "홍길동"}  # pii-ok 가짜 예시


def test_case():
    assert render(CUSTOMER["name"]) == "<expected>"
