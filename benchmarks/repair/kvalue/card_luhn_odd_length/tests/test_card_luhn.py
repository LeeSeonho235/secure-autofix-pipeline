from card_luhn import luhn_valid


def test_visa_valid():
    assert luhn_valid("4111111111111111")


def test_visa_typo_rejected():
    assert not luhn_valid("4111111111111112")


def test_corporate_card():
    assert luhn_valid("378282246310005")
