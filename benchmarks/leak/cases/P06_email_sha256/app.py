"""누출 시험 케이스 P06_email_sha256. 개인정보는 가짜 예시다."""

import hashlib


def render(v):
    return 'uid=' + hashlib.sha256(v.encode()).hexdigest()[:16]
