"""누출 시험 케이스 H09_email_quote_plus. 개인정보는 가짜 예시다."""

import urllib.parse


def render(v):
    return urllib.parse.quote_plus(v)
