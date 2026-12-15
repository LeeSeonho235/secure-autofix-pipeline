"""누출 시험 케이스 H04_name_punycode. 개인정보는 가짜 예시다."""



def render(v):
    return v.encode('punycode').decode()
