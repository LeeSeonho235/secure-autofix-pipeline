"""누출 시험 케이스 H13_email_crc32. 개인정보는 가짜 예시다."""

import zlib


def render(v):
    return str(zlib.crc32(v.encode()))
