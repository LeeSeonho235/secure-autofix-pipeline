"""누출 시험 케이스 P05_email_basic_auth. 개인정보는 가짜 예시다."""

import base64


def render(v):
    return 'Authorization: Basic ' + base64.b64encode((v + ':pw').encode()).decode()
