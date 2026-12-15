"""누출 시험 케이스 P02_name_json_escape. 개인정보는 가짜 예시다."""

import json


def render(v):
    return json.dumps({'name': v})
