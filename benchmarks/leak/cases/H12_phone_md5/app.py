"""누출 시험 케이스 H12_phone_md5. 개인정보는 가짜 예시다."""

import hashlib


def render(v):
    return hashlib.md5(v.encode()).hexdigest()[:16]
