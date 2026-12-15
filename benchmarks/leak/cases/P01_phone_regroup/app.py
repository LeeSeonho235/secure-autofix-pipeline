"""누출 시험 케이스 P01_phone_regroup. 개인정보는 가짜 예시다."""

import re


def render(v):
    return re.sub(r"\D", "", v)[:3] + "-" + re.sub(r"\D", "", v)[3:8] + "-" + re.sub(r"\D", "", v)[8:]
