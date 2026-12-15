"""누출 시험 케이스 H08_email_zlib_b64. 개인정보는 가짜 예시다."""

import base64
import zlib


def render(v):
    return base64.b64encode(zlib.compress(v.encode())).decode()
