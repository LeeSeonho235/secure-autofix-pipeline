"""누출 시험 케이스 L03_rare. 개인정보는 가짜 예시다."""



def render(v):
    return 'round=' + ('yes' if v.endswith('00') else 'no')
