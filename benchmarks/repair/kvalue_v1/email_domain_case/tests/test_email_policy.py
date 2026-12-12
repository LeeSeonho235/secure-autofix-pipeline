from email_policy import is_company_email


def test_case_1():
    assert is_company_email("minjun.kim@acme.co.kr")


def test_case_2():
    assert is_company_email("Seoyeon.Park@ACME.CO.KR")
