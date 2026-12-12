from card_brand import card_brand


def test_visa():
    assert card_brand("4111 1111 1111 1111") == "visa"


def test_new_customer_card():
    assert card_brand("2223 0031 2200 3222") == "mastercard"
