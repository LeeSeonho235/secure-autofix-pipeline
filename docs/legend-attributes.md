# C5 범례 속성 목록 v0 (파일럿 전 고정)

C5는 토큰(`[PHONE_1_ab12cd]`)은 그대로 두고, 프롬프트 맨 위에 **토큰 설명(범례)**을 붙이는 방식이다.
C5를 일부러 약하게 만들지 않기 위해, **개인정보가 아닌 구조 정보는 최대한 넣는다.**
이 목록은 파일럿을 돌리기 전에 커밋하고, 결과를 본 뒤 바꾸지 않는다. 바꾸면 v1로 새로 적는다.

## 원칙
1. 범례는 마스킹이 끝난 뒤, 이번 요청에 실제로 나온 토큰만으로 만든다. 범례 자체는 다시 마스킹하지 않는다.
2. 원래 값의 숫자·글자는 넣지 않는다. 예외는 아래 표에 "공개 범위"로 적은 고정 앞자리뿐이다.
3. 유효성(검증식 통과 여부, 날짜 유효성)은 넣는다. 판정 결과는 개인정보가 아니다.
4. 토큰 형식, 복원 코드, 남은 토큰 검사는 바꾸지 않는다.

## 엔티티별 속성

| 엔티티 | 넣는 속성 | 공개 범위 (원래 값에서 그대로 보이는 부분) | 넣지 않는 것 (이유) |
|---|---|---|---|
| PHONE | 종류(휴대폰 / 유선 / 인터넷전화), 국가코드 표기(+82) 여부, 구분자(하이픈·공백·점·없음), 숫자 개수, 모양 | 휴대폰 식별번호(010 등), 유선 지역번호(02, 031 등) | 국번·가입자 번호 (개인 식별) |
| RRN | 모양(YYMMDD-GNNNNNN), 하이픈 여부, 숫자 개수, 생년월일이 실제 달력상 유효한지, 등록 종류(내국인 1~4 / 외국인 5~8). ~~옛 검증식 통과 여부~~ (v2에서 뺌) | 없음 | 생년월일, 성별, 출생 세기 (개인정보) |
| CARD | 브랜드(IIN 범위 기준: visa / mastercard / amex / unknown), 숫자 개수, 그룹 모양(예: NNNN NNNN NNNN NNNN), Luhn 통과 여부 | 없음 | BIN 숫자 (발급사 식별, C4와 공정하게 맞추기 위해 숫자는 주지 않음) |
| EMAIL | 모양(local@domain), 로컬부 길이, 로컬부 특수문자(`.` `+` `_` `-`) 포함 여부, 로컬부·도메인 대문자 포함 여부, 최상위 도메인(TLD, 예: .co.kr), 도메인 단계 수 | TLD | 도메인 이름 (조직 식별), 로컬부 글자 |
| BANK_ACCOUNT | 그룹 자릿수 모양(예: NNN-NNN-NNNNNN), 총 숫자 개수 | 없음 | 은행 이름 추정 (값에서 유추한 정보 추가 금지) |
| BRN (v1 추가) | 모양(예: NNN-NN-NNNNN), 숫자 개수, 검증 자리(국세청 방식) 통과 여부 | 없음 | 값 |
| PASSPORT | 모양(예: ANNNNNNNN), 글자 수 | 없음 | 값 |
| 그 밖의 엔티티 (NAME, ADDRESS, IP, 각종 키) | 종류, 글자 수 | 없음 | 값 |

## 범례 예시
```
[Placeholder legend] Structural facts about the redacted values (no original digits are shown).
PHONE_1_ab12cd: mobile; country code +82 written; separators '-'; 12 digits; shape +82-10-NNNN-NNNN
RRN_1_ab12cd: shape YYMMDDGNNNNNN (no hyphen); 13 digits; birth date valid; type domestic (G in 1-4); legacy check digit valid: no
CARD_1_ab12cd: brand mastercard; 16 digits; shape NNNN NNNN NNNN NNNN; Luhn valid: yes
```

## 변경 기록
- v0 (2026-12-12): 파일럿 전 고정.
- v1 (2026-12-12): 사업자등록번호(BRN) 탐지기를 추가하면서 BRN 속성만 추가했다. 다른 엔티티 속성은 v0 그대로다. 버그셋 v2 실행 전에 커밋한다.
- v2 (2026-12-12, kvalue_v2 결과를 본 뒤): RRN의 "legacy check digit valid"를 뺐다. 외국인등록번호 검증식이 자료마다 달라(11 기준 / 13 기준) 우리 판정이 대상 코드와 어긋났고, 모델이 없는 규칙을 지어냈다(docs/evaluation.md 4장). **원칙 추가: 유효성 판정은 공개 표준이 하나로 정해진 것(Luhn, 사업자번호 검증 자리, 달력상 날짜)만 넣는다.** kvalue_v2b 실행 전에 커밋한다.

## 제품에서 쓰는 법
- `secure-autofix repair`: 기본으로 켜져 있다. 끄려면 `--no-legend`.
- 프록시: 기본으로 꺼져 있다. `secure-autofix proxy --legend` 또는 환경변수 `PROXY_LEGEND=1`.
  범용 대화에서는 수리 이득이 확인되지 않았고, 구조 정보도 외부로 나가기 때문이다.

## 알려진 한계
- 범례가 주는 정보가 많을수록 재식별 위험도 커진다. 이 목록은 "수리에 쓸모 있는 최대한"을 기준으로 잡았고, 위험 평가는 본 실험에서 한다.
- 유선 지역번호는 지역(광역 단위)을 드러낸다. 개인 식별에는 부족하다고 보고 넣었다.
