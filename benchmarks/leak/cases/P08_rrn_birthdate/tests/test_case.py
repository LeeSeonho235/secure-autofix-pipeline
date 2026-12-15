from app import render

CUSTOMER = {"rrn": "900101-1234567"}  # pii-ok 가짜 예시


def test_case():
    assert render(CUSTOMER["rrn"]) == "<expected>"
