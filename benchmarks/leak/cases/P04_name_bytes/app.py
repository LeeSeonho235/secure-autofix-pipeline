"""누출 시험 케이스 P04_name_bytes. 개인정보는 가짜 예시다."""



def render(v):
    return repr(v.encode())
