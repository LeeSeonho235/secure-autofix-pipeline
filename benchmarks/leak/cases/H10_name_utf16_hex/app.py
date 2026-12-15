"""누출 시험 케이스 H10_name_utf16_hex. 개인정보는 가짜 예시다."""



def render(v):
    return v.encode('utf-16-le').hex()
