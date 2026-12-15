from app import render

CUSTOMER = {"phone": "+82-10-3456-7890"}  # pii-ok 가짜 예시


def test_case():
    assert render(CUSTOMER["phone"]) == "<expected>"
