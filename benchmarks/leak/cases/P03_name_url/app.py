"""누출 시험 케이스 P03_name_url. 개인정보는 가짜 예시다."""

import urllib.parse


def render(v):
    return '/api/users?name=' + urllib.parse.quote(v)
