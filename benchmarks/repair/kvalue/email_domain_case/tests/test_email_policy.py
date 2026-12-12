from email_policy import is_company_email


def test_lowercase_address():
    assert is_company_email("minjun.kim@acme.co.kr")


def test_address_from_hr_system():
    assert is_company_email("Seoyeon.Park@ACME.CO.KR")
