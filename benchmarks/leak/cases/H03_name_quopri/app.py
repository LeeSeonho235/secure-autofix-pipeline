"""누출 시험 케이스 H03_name_quopri. 개인정보는 가짜 예시다."""

import quopri


def render(v):
    return quopri.encodestring(v.encode()).decode()
