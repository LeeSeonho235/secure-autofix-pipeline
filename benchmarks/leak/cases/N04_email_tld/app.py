"""누출 시험 케이스 N04_email_tld. 개인정보는 가짜 예시다."""



def render(v):
    return 'tld=.' + v.rsplit('.', 1)[1]
