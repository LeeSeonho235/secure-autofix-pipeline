"""누출 시험 케이스 L01_parity. 개인정보는 가짜 예시다."""



def render(v):
    return 'last=' + ('odd' if int(v[-1]) % 2 else 'even')
