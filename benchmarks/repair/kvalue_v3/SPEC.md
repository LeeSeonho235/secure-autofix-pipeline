# kvalue_v3 데이터 명세

## 분석 단위

버그 한 건은 부모 커밋과 이를 고친 커밋 한 쌍이다. 같은 결함으로 여러 입력이 실패해도 하나로 센다. 표본은 사전 등록 순서로 고정했다. 후보 25개를 무작위 추출한 결과가 아니며, GitHub 전체를 망라하지 않는다. 버그 구현은 외부 개발자가 작성했고, 파일럿 범위 선정과 의존성 분리, 테스트 포팅은 팀이 담당했다.

| bug_id | 수정 커밋 | 상위 프로젝트 | 입력 | 검증 경계 | 이전과 유사한 유형 |
|---|---|---|---|---|---|
| pydantic_luhn_carry | [4f8f939](https://github.com/pydantic/pydantic/commit/4f8f9396906a094626b770fb7cc8eecf03770ffe) | Pydantic | CARD | 두 배 연산 후 9 초과 시 합산 | v1·v2·v2b Luhn |
| email_role_typo | [b0f6661](https://github.com/JoshData/python-email-validator/commit/b0f6661140bb9ca907f854be0f623e6d6be3c80e) | python-email-validator | EMAIL | 예약 사서함과 일반 사서함의 대소문자 처리 | v1 이메일 대소문자 |
| email_domain_length | [8d2610a](https://github.com/JoshData/python-email-validator/commit/8d2610ad0dc519befea020b07cc52c726bb1641e) | python-email-validator | EMAIL | ASCII 도메인 253/254자와 전체 길이 오류 구별 | 신규 |
| pydantic_name_email_quote | [deeb110](https://github.com/pydantic/pydantic/commit/deeb110e711ba38f91326430b2bbdf4e72d08976) | Pydantic | EMAIL | 표시 이름이 이메일인 경우의 직렬화 | 신규 |
| mastercard_bin_overmatch | [a55c62d](https://github.com/python-validators/validators/commit/a55c62ddd300f386d18993c3a9a356ed46199c4d) | validators | CARD | MIR을 Mastercard로 잘못 분류 | v1 Mastercard 2계열 |
| email_local_64_octets | [40cac07](https://github.com/python-validators/validators/commit/40cac07f3610e418505f72089a77b2b3fc388d1f) | validators | EMAIL | 로컬부 64/65바이트 | 신규 |
| domain_label_63 | [2400329](https://github.com/django/django/commit/24003295088ec24d823f66bd5c8b917478b24c5d) | Django | EMAIL | 개별 도메인 레이블 63/64자 | 신규 |

`overlap_families`는 오류 계열이 유사하면 보수적으로 표시한다. Luhn의 자리 합산과 기존 홀짝 오류, 로컬부와 도메인의 대소문자, Mastercard 범위 과잉 허용과 누락은 각각 다른 실제 수정이다. 전체 7건과 유사 유형을 뺀 4건을 구분한다. 후자는 모두 이메일이고 길이 경계가 3건이다. 같은 프로젝트의 공통 구현과 문제의 유사성 때문에 독립성에 한계가 있다.

## 원본과 팀 코드의 경계

| 사례 | 수정 전·후에 같은 방식으로 옮긴 부분 | 바뀐 실행 환경과 테스트 |
|---|---|---|
| pydantic_luhn_carry | types.py의 validate_luhn_check_digit | 예외 클래스를 대체했다. 고정본 VALID_VISA와 Luhn 직접 검사를 조합하고 4242 계열 정상 벡터 및 팀이 만든 두 자리 음성 대조군을 썼다. |
| email_role_typo | rfc_constants.py 목록, validate_email.py의 정규화 분기와 주소 조립 | ASCII 주소 분리와 결과 객체를 단순화했다. 수정 커밋에 테스트가 없어 팀이 예약·일반 이름 4건을 작성했다. |
| email_domain_length | rfc_constants.py 상수, syntax.py의 길이 검사와 메시지 생성 | ASCII 경로만 이어 붙였다. 상위 오류 문자열 두 개와 정상 대조군을 검사한다. 수정 전에도 긴 주소는 전체 길이 제한에서 거부된다. |
| pydantic_name_email_quote | NameEmail 생성자 및 __str__ | 모델 파싱과 JSON 왕복을 생략하고 가상 도메인으로 바꾼 뒤 직렬화를 직접 검사한다. |
| mastercard_bin_overmatch | card_number와 mastercard 본문 | 문서와 데코레이터를 떼고 내부 반환값의 참·거짓을 본다. 공개 MIR 2개와 대조 카드 3개를 사용한다. |
| email_local_64_octets | email 함수와 두 정규식 | 문서와 데코레이터를 제외했다. 65바이트는 상위 회귀 입력이고 나머지는 팀 대조군이다. |
| domain_label_63 | EmailValidator 클래스에서 동등성 메서드까지의 앞부분 | 번역·텍스트 변환·예외·IP 검사를 어댑터로 대체했다. 상위 경계 입력을 리터럴로 펼치고 .test를 사용했다. |

부모·수정본의 원본 줄 범위는 [생성기 extract](../../../scripts/build_kvalue_v3.py)에 고정했다. 들여쓰기의 의미는 유지하고 줄 끝 공백은 정리했다. 의존성 대체는 양쪽에 동일하다. 전체 라이브러리의 설치·통합 테스트나 DNS, 국제화 전체 경로, 운영 중 장애의 빈도를 검증한 자료가 아니다.

## 파일 형식

- `sources.json.candidates`에는 선정·보류·제외 전부가 있다. 각 레코드는 bug_id, repository, source_url, buggy_commit, fixed_commit, license, license_url, bug_type, sensitive_data_type, test_origin, reproduction_status, masking_status, selection_reason, exclusion_reason과 유사 유형을 기록한다. 보류·제외의 not_run은 정적 검토만 했다는 뜻이다.
- 선정 사례는 `upstream_sha256`에 두 커밋의 원본 파일과 고정본 테스트의 해시를 넣었다. `test_evidence`는 상위 테스트에서 확인할 근거, `cases`의 배열 순서는 test_case_1부터의 번호다. origin이 upstream-adapted이면 상위 의도나 벡터를 옮겼고 team이면 팀이 작성했다. 수정 없이 복사한 상위 테스트는 없다. check는 검토 대상인 pytest 본문, regression은 부모에서 실패해야 하는지, labels는 입력·기대값의 정답 문자열이다.
- 기존 manifest의 id·path·target·oracle·test_cmd를 유지한다. 각 작업 폴더에는 `subject.py`, `tests/test_cases.py`, 라이선스만 있다. 정답은 작업 폴더 밖 `_oracle`에 있다. 원본 파일은 바이트 기준, 생성 파일은 UTF-8과 LF 기준으로 SHA-256을 대조한다. 추가 고지는 끝의 빈 줄을 정리했다.
- 기본 마스커의 (시작, 끝, 종류)를 대상 코드와 테스트의 정답 범위와 대조한다. 실패 입력은 단독으로도 전체 일치해야 한다. 알려진 오탐은 그대로 기록하며 입력과 무관한 탐지만 있는 사례는 탈락시킨다. 승인된 가상 입력만 포함하므로 실제 PII 탐지율로 일반화할 수 없다.

## 라이선스 고지

| 적용 범위 | 고지 |
|---|---|
| pydantic_luhn_carry / pydantic_name_email_quote | 서로 다른 시점의 MIT [고지 1](pydantic_luhn_carry/LICENSE) · [고지 2](pydantic_name_email_quote/LICENSE) |
| email_role_typo / email_domain_length | 같은 프로젝트의 서로 다른 시점에 [CC0-1.0](email_role_typo/LICENSE)과 [Unlicense](email_domain_length/LICENSE)가 적용된다. |
| mastercard_bin_overmatch | [MIT](mastercard_bin_overmatch/LICENSE) 및 참조 구현 [mmcloughlin/luhn의 MIT](mastercard_bin_overmatch/LICENSE.luhn) |
| email_local_64_octets | [MIT](email_local_64_octets/LICENSE) 및 원본에 명시된 [Django BSD-3-Clause](email_local_64_octets/LICENSE.django) |
| domain_label_63 | [Django BSD-3-Clause](domain_label_63/LICENSE) |

모든 고지는 대응하는 정답 파일에도 적용된다. 추가 고지는 출처에 명시된 파생 관계에 맞춰 보존했다. 고지 파일을 확인한 참조 SHA와 원저자가 실제로 참조한 버전은 다를 수 있다. 보류·제외 사례는 메타데이터만 배포한다.
