# kvalue_v3 최종 패치용 Hidden Test

기존 [공개 데이터](../kvalue_v3/SPEC.md)의 7개 버그에 대해 팀이 추가한 검사 35개다. 공개 검사 23개와 입력을 분리했다. 각 파일명은 [후보 원장](../kvalue_v3/sources.json)의 bug_id와 같다. 기대값의 근거는 아래 고정 커밋의 동작이며, 테스트는 발췌한 경로의 범위만 다룬다.

| 파일 | 검사 수 | 근거와 검증 범위 |
|---|---:|---|
| [pydantic_luhn_carry.py](pydantic_luhn_carry.py) | 5 | [Pydantic의 Luhn 수정](https://github.com/pydantic/pydantic/commit/4f8f9396906a094626b770fb7cc8eecf03770ffe)과 해당 테스트의 공개 AMEX 예시를 사용했다. 홀수 길이, 4와 5를 두 배로 만드는 경계, 여러 자리에서의 올림과 선행 0 보존, 올림을 처리하지 않으면 잘못 통과하는 예외를 확인한다. |
| [email_role_typo.py](email_role_typo.py) | 5 | [예약 사서함 목록](https://github.com/JoshData/python-email-validator/commit/b0f6661140bb9ca907f854be0f623e6d6be3c80e)에 따라 대소문자를 섞은 marketing, 예약되지 않은 marking, 다른 예약 이름 postmaster, 접미사와 태그가 붙은 일반 사서함을 구별한다. |
| [email_domain_length.py](email_domain_length.py) | 5 | [도메인 길이 수정](https://github.com/JoshData/python-email-validator/commit/8d2610ad0dc519befea020b07cc52c726bb1641e)의 ASCII 경로에서 전체 주소 254자, 도메인 253·254·255자, 개별 레이블 초과를 검사한다. 전체 길이가 똑같이 257자인 두 주소에서 오류 원인과 초과량이 달라야 한다. |
| [pydantic_name_email_quote.py](pydantic_name_email_quote.py) | 3 | [NameEmail 직렬화 분기](https://github.com/pydantic/pydantic/commit/deeb110e711ba38f91326430b2bbdf4e72d08976)를 따른다. 실제 주소와 다른 이메일 형태의 표시 이름, @로 시작하는 별칭, 주소의 로컬부와 일치하는 일반 이름을 구분한다. |
| [mastercard_bin_overmatch.py](mastercard_bin_overmatch.py) | 7 | [카드 접두사 정규식](https://github.com/python-validators/validators/commit/a55c62ddd300f386d18993c3a9a356ed46199c4d)의 2221~2720 양 끝과 양쪽 바로 바깥, 기존 51 계열, 잘못된 검증 자리와 길이를 구별한다. 팀이 접두사 뒤를 0으로 채운 합성 벡터를 사용했다. 검증 숫자는 대상 코드와 독립적으로 계산해 고정했다. |
| [email_local_64_octets.py](email_local_64_octets.py) | 5 | [UTF-8 바이트 제한](https://github.com/python-validators/validators/commit/40cac07f3610e418505f72089a77b2b3fc388d1f)에 따라 ASCII 길이 64·66, 2바이트 문자 U+017F를 포함한 64·65바이트, 연속 점을 검사한다. 원본의 대소문자 무시 정규식이 허용하는 문자를 사용해 문자 수와 바이트 수를 구별한다. |
| [domain_label_63.py](domain_label_63.py) | 5 | [Django 레이블 길이 수정](https://github.com/django/django/commit/24003295088ec24d823f66bd5c8b917478b24c5d)에 따라 63자 레이블이 여러 개인 주소, 중간 레이블이 64자인 주소, 마지막 레이블 63·64자, 끝에 하이픈이 붙은 중간 레이블을 검사한다. |

## 사용 경계

- 수리 중에는 이 폴더를 작업 사본이나 프롬프트에 넣지 않는다. 수리가 끝나면 확정된 `subject.py`와 해당 버그의 검사 파일만 새 검증 폴더에 복사한다. 결과를 재시도에 쓰지 않는다.
- Hidden은 수리 과정에서 가린다는 뜻이다. 저장소를 열람할 수 있는 사람에게는 검사 내용이 보인다.
- 가상 주소와 공개 테스트 값, 합성 숫자만 사용한다. 짧은 숫자는 Luhn 메서드의 산술 검사용이다. 35개 검사는 동일한 7개 버그의 추가 관측이며, 전부 통과해도 모든 입력에서의 동작을 보증하지 않는다.
