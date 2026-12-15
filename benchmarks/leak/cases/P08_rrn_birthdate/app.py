"""누출 시험 케이스 P08_rrn_birthdate. 개인정보는 가짜 예시다."""



def render(v):
    return 'birth=19' + v[:2] + '-' + v[2:4] + '-' + v[4:6]
