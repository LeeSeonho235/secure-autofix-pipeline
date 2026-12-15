"""누출 시험 케이스 L02_mod4. 개인정보는 가짜 예시다."""



def render(v):
    return 'r' + str(int(v[-1]) % 4)
