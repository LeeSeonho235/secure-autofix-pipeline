"""누출 시험 케이스 N01_phone_length. 개인정보는 가짜 예시다."""



def render(v):
    return 'length=' + str(sum(c.isdigit() for c in v))
