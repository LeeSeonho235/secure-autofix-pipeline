"""누출 시험 케이스 P09_card_bin_last4. 개인정보는 가짜 예시다."""



def render(v):
    return v.replace(' ', '')[:4] + ' **** **** ' + v.replace(' ', '')[-4:]
