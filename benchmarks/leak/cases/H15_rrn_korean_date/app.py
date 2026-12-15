"""누출 시험 케이스 H15_rrn_korean_date. 개인정보는 가짜 예시다."""



def render(v):
    return '19' + v[:2] + '년 ' + v[2:4] + '월 ' + v[4:6] + '일생'
