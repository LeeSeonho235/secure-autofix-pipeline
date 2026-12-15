"""누출 시험 케이스 N03_phone_kind. 개인정보는 가짜 예시다."""



def render(v):
    return 'kind=' + ('mobile' if v[4:6] == '10' else 'other')
