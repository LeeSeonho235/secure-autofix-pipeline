from app import render

CUSTOMER = {"card": "4012 8888 8888 1881"}  # pii-ok 가짜 예시


def test_case():
    assert render(CUSTOMER["card"]) == "<expected>"
