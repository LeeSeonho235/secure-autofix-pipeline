# 외부 자연 버그 검증 보고서

2026-12-15 KST · Secure AutoFix Pipeline v0.5 · 로컬 브랜치 `feat/kvalue-v3-external-benchmark`

**7개 외부 버그의 실패와 수정 후 통과를 확인했다.** 검증 단위는 원본에서 발췌한 로직과 고정된 테스트다. 정답 패치를 넣은 28회는 평가 시스템 점검에만 사용했다. 유료 API 호출과 크레딧 사용은 0이다. 실제 모델의 성공률과 조건 간 성능 차이는 아직 측정하지 않았다.

## 1. 기존 구조와 작업 경계

기준은 [main 488816d](https://github.com/LeeSeonho235/secure-autofix-pipeline/commit/488816d8722c77e5203cd0c788e3dd15e3400259)이다. AGENTS.md는 없었다. README, 로드맵, 평가 문서, 사전 등록과 결과, v1·v2·v2b의 명세·manifest·선택 자료, 생성기와 평가기, 마스킹·에이전트·샌드박스 코드, Eval 워크플로를 확인했다. 열린 [PR #26](https://github.com/LeeSeonho235/secure-autofix-pipeline/pull/26)은 E5 샌드박스 평가다. PR의 6개 파일과 이번 변경 경로는 겹치지 않는다.

| 기존 자료 | 확인한 특징 | v3 적용 |
|---|---|---|
| v1 | 팀이 만든 8건의 테스트 이름 중립화 | 중립 이름 유지, 유사 오류 별도 표시 |
| v2·v2b | python-stdnum 변이 24건 및 남은 변이 11건 | 실제 수정 전후 SHA를 사용하고 대조 검사 유지 |
| 마스킹 엔진 | 기본 탐지와 전파, 가역 토큰, 변수형 표현, 구조 범례 | 동일 엔진으로 입력 전체 범위와 코드·테스트 내 위치 대조 |
| eval_repair.py | scripted oracle, 계측 게이트웨이, 반복별 results.json | 정답 응답, Meter, MeteredGateway, RepairAgent와 JUnit 판정 재사용 |
| eval.yml | 수동 실행 시 실제 서비스 연결 확인과 모델 호출 | 변경·실행하지 않았다. v3는 직접 manifest를 지정한다. |

## 2. 조사와 라이선스

우선 커밋 세 건에서 시작해 이메일, 카드, 국제전화, IP, 날짜 관련 수정 이력과 회귀 테스트를 확인했다. [후보 원장](../benchmarks/repair/kvalue_v3/sources.json)의 25건 모두 GitHub 비교에서 수정본이 부모보다 한 커밋 앞섰고 뒤처진 커밋은 0개였다. 각 수정 시점의 고지 파일도 확인했다. 검색한 범위에서 추린 목적 표본이다.

| 저장소 | 조사 | 선정 | 해당 시점의 라이선스 |
|---|---:|---:|---|
| [pydantic/pydantic](https://github.com/pydantic/pydantic) | 4 | 2 | MIT |
| [JoshData/python-email-validator](https://github.com/JoshData/python-email-validator) | 5 | 2 | Unlicense 또는 CC0-1.0, 커밋별 구분 |
| [python-validators/validators](https://github.com/python-validators/validators) | 5 | 2 | MIT, 이메일의 Django BSD-3-Clause와 카드의 luhn MIT 고지 추가 |
| [django/django](https://github.com/django/django) | 4 | 1 | BSD-3-Clause |
| [pydantic/pydantic-extra-types](https://github.com/pydantic/pydantic-extra-types) | 4 | 0 | MIT |
| [django-phonenumber-field/django-phonenumber-field](https://github.com/django-phonenumber-field/django-phonenumber-field) | 2 | 0 | MIT |
| [scrapinghub/dateparser](https://github.com/scrapinghub/dateparser) | 1 | 0 | BSD-3-Clause |

상위 코드를 재배포하는 7건은 부모와 수정본의 원본 고지가 같은지 검사했다. [고지의 적용 범위](../benchmarks/repair/kvalue_v3/SPEC.md)에는 추가 저작권 자료를 포함했다.

## 3. 전체 후보와 판단

7건 선정, 5건 보류, 13건 제외다. 보류·제외는 정적 검토 결과이며 마스킹 실패나 재현 실패로 실측 집계하지 않았다. 새 후보로 사전 등록 표본을 교체하지 않았다.

| 번호 | 프로젝트 | 수정 커밋 | 결정 | 오류와 판단 근거 |
|---:|---|---|---|---|
| 1 | Pydantic | [4f8f939](https://github.com/pydantic/pydantic/commit/4f8f9396906a094626b770fb7cc8eecf03770ffe) | 선정 | 두 배 연산 뒤 자리 합산이 누락됐다. 공개 Visa 예시로 재현했다. |
| 2 | python-email-validator | [b0f6661](https://github.com/JoshData/python-email-validator/commit/b0f6661140bb9ca907f854be0f623e6d6be3c80e) | 선정 | 예약 사서함 목록의 오타가 일반 사서함과 예약 사서함의 정규화 결과를 뒤바꾼다. 팀이 회귀 검사를 추가했다. |
| 3 | python-email-validator | [8d2610a](https://github.com/JoshData/python-email-validator/commit/8d2610ad0dc519befea020b07cc52c726bb1641e) | 선정 | 전체 주소 초과와 도메인 초과를 잘못 구분한다. 원본 오류 메시지로 확인했다. |
| 4 | Pydantic | [deeb110](https://github.com/pydantic/pydantic/commit/deeb110e711ba38f91326430b2bbdf4e72d08976) | 선정 | 표시 이름이 이메일일 때 직렬화 과정에서 인용부호가 빠진다. |
| 5 | validators | [a55c62d](https://github.com/python-validators/validators/commit/a55c62ddd300f386d18993c3a9a356ed46199c4d) | 선정 | MIR을 Mastercard로 분류한다. 공개 테스트 카드 두 개로 같은 결함을 확인했다. |
| 6 | validators | [40cac07](https://github.com/python-validators/validators/commit/40cac07f3610e418505f72089a77b2b3fc388d1f) | 선정 | 로컬부가 65바이트인 주소를 허용한다. 64바이트 대조군과 비교했다. |
| 7 | Django | [2400329](https://github.com/django/django/commit/24003295088ec24d823f66bd5c8b917478b24c5d) | 선정 | 도메인 레이블 하나가 64자여도 허용한다. 63자 대조군과 비교했다. |
| 8 | Pydantic | [3f04bb3](https://github.com/pydantic/pydantic/commit/3f04bb3200fe2093920451749c7e8a43793e671b) | 보류 | Mastercard 길이 검사를 건너뛴다. 회귀 테스트에서 실제 카드와 다른 브랜드를 모의 객체에 주입해야 한다. |
| 9 | Pydantic | [7704ff8](https://github.com/pydantic/pydantic/commit/7704ff857e911d6e2a333ff81334924769e1604e) | 보류 | 일반 이메일 로컬부까지 소문자로 바꾼다. 별도 이메일 검증 의존성의 분리가 필요하다. |
| 10 | python-email-validator | [b73d010](https://github.com/JoshData/python-email-validator/commit/b73d010bb3db70547199f39fd85d2286a7f6f476) | 제외 | 이스케이프된 주소 원문이 변한다. 전체 입력 탐지가 어렵고 세 모듈을 바꾼다. |
| 11 | python-email-validator | [da48fd1](https://github.com/JoshData/python-email-validator/commit/da48fd13bcccc0df52d90f4709d3cf9ec257e181) | 제외 | 암묵적 MX 값으로 IP를 반환한다. 도메인 단독 입력과 DNS 응답에 의존한다. |
| 12 | python-email-validator | [3b1b45c](https://github.com/JoshData/python-email-validator/commit/3b1b45c1fba162b509ad008584281f2c29c95434) | 제외 | 외부에서 도달할 수 없는 주소도 메일 수신 가능으로 판정한다. 모의 DNS 응답이 결함을 좌우한다. |
| 13 | validators | [9a045bb](https://github.com/python-validators/validators/commit/9a045bb5f76fb27b23dbc7a809fe79b22334d057) | 보류 | IPv4를 IPv6로 인정한다. IP는 C6에서 길이만 제공하므로 별도 표본으로 보류했다. |
| 14 | validators | [7c0e605](https://github.com/python-validators/validators/commit/7c0e605392040d7413621584f1d544b24a6a83df) | 보류 | private=False에서도 비사설 주소를 거부한다. IP 옵션과 길이만 제공되는 조건을 별도 검토한다. |
| 15 | validators | [c056d64](https://github.com/python-validators/validators/commit/c056d6447d3ba5992163e840f8ce706ca2d31bc8) | 제외 | 네 자리 옥텟을 인정한다. 네 자리 입력 전체가 현재 IP 패턴에 맞지 않는다. |
| 16 | Django | [1f8bb95](https://github.com/django/django/commit/1f8bb95cc2286a882e0f7a4692f77b285d811d11) | 제외 | 주소 구분자 등을 길이 제한에 반영하지 않았다. 후속 레이블 제한에서 철회된 경계를 중복 집계하지 않았다. |
| 17 | Django | [4cfbde7](https://github.com/django/django/commit/4cfbde71a33973cb8c8da406b2523dfc742358e7) | 제외 | 이메일 끝의 점을 허용한다. 그 점이 마스킹 범위 밖에 남는다. |
| 18 | Django | [aa5d307](https://github.com/django/django/commit/aa5d307da65cb0933172c9640efeb44d94323be5) | 제외 | 인용된 로컬부의 이스케이프 범위가 틀렸다. 인용부호·제어 문자를 포함한 입력 전체가 탐지 패턴 밖이다. |
| 19 | pydantic-extra-types | [271ce8c](https://github.com/pydantic/pydantic-extra-types/commit/271ce8ccc38b0be71e19470973bc28366ff58c16) | 보류 | Verve 접두사를 Discover로 먼저 분류한다. 표본을 고정한 뒤 확인해 다음 표본 후보로 남겼다. |
| 20 | pydantic-extra-types | [bcab540](https://github.com/pydantic/pydantic-extra-types/commit/bcab54031e1b174aca24b8b3a5a6b6301455f32d) | 제외 | JCB 17·18자리 길이를 거부한다. 연속 숫자 16자라는 현재 카드 탐지 상한을 넘는다. |
| 21 | pydantic-extra-types | [5ebc5bb](https://github.com/pydantic/pydantic-extra-types/commit/5ebc5bba58605c656a821eed773973725e35cf83) | 제외 | 위 첨자 숫자도 십진수로 인정한다. 원본 회귀 입력은 카드 형태가 아닌 한 글자다. |
| 22 | pydantic-extra-types | [d3ded4c](https://github.com/pydantic/pydantic-extra-types/commit/d3ded4c1ac3b2fce182f0f6af8f0009fd88d3927) | 제외 | 국내 형식으로 변환하면서 외국 번호의 국가코드가 사라진다. 원본 입력이 한국 번호가 아니며 별도 전화번호 라이브러리가 필요하다. |
| 23 | django-phonenumber-field | [5841446](https://github.com/django-phonenumber-field/django-phonenumber-field/commit/5841446413cf8d489560d84e0ba679374e1875da) | 제외 | 번호 저장·조회 중 지역을 잃는다. 스위스 번호와 Django ORM에 의존한다. |
| 24 | django-phonenumber-field | [882cee6](https://github.com/django-phonenumber-field/django-phonenumber-field/commit/882cee62991c930f835b080e1554e9a8dee85110) | 제외 | 공통 국가코드를 쓰는 지역을 구별하지 못한다. 분리된 해외 번호와 여러 모듈을 사용한다. |
| 25 | dateparser | [6b5f17d](https://github.com/scrapinghub/dateparser/commit/6b5f17d35a7bc4d5aa62ca4c90eea19d7e343490) | 제외 | 평년 366일을 다음 해로 넘긴다. 연도와 연중 일수만으로는 기본 탐지 대상이 되지 않는다. |

## 4. 재현 결과

[사전 등록](prereg/2026-12-15-kvalue-v3.md)을 `5d87d83`에 먼저 기록했다. 선정한 7개 수정은 모두 [데이터 명세](../benchmarks/repair/kvalue_v3/SPEC.md)의 발췌 범위에서 재현됐다. 상위 테스트를 옮긴 검사 14개와 팀 추가 검사 9개다. 상위 회귀 의도를 활용한 버그는 6개이고, 예약 사서함 1개는 전부 팀 테스트다.

| bug_id | 수정 전 실패 | 수정 전 통과 | 수정 후 통과 | 정답 범위 탐지 | 오탐 |
|---|---:|---:|---:|---:|---:|
| pydantic_luhn_carry | 1 | 2 | 3/3 | 2/2 | 0 |
| email_role_typo | 2 | 2 | 4/4 | 8/8 | 0 |
| email_domain_length | 1 | 2 | 3/3 | 3/3 | 1 |
| pydantic_name_email_quote | 1 | 1 | 2/2 | 5/5 | 0 |
| mastercard_bin_overmatch | 2 | 3 | 5/5 | 5/5 | 0 |
| email_local_64_octets | 1 | 2 | 3/3 | 3/3 | 0 |
| domain_label_63 | 1 | 2 | 3/3 | 3/3 | 0 |
| **합계** | **9** | **14** | **23/23** | **29/29** | **1** |

테스트 ID는 전후 동일했다. import 오류·skip은 없었다. 카나리는 테스트 수에서 뺐다. 예약 사서함과 카드 브랜드에서 각각 두 입력이 실패했지만 한 버그로 셌다. 길이 관련 세 오류는 전체 도메인, 로컬부 바이트 수, 개별 레이블을 따로 다룬다.

## 5. 마스킹과 oracle

수정 전 실패를 유발한 입력 9개를 단독 검사했을 때 종류와 전체 값이 모두 일치했다. 대상 코드와 테스트를 함께 검사한 29개 정답 위치에서 누락은 0개였다. 한 곳에서 RFC 5321의 절 번호 `4.5.3.1`을 IP로 잘못 탐지했다. 해당 주석과 오탐을 그대로 남겼다. 가렸다가 복원한 코드·테스트는 7건 모두 원문과 같았다.

| 조건 | 정답 패치 적용 / JUnit 확인 | 가상 원문 잔존 | 별도 파생값 잔존 | 총 입력 글자 수 |
|---|---|---:|---:|---:|
| C0 원문 | 7/7 · 7/7 | 24 | 1 | 29,983 |
| C2 토큰 | 7/7 · 7/7 | 0 | 0 | 28,757 |
| C2v 변수형 | 7/7 · 7/7 | 0 | 0 | 28,829 |
| C6 구조 | 7/7 · 7/7 | 0 | 0 | 31,899 |

- [원자료](prereg/results/2026-12-15-kvalue-v3/oracle.json)에서 원문 잔존은 요청마다 서로 다른 정답값이 한 번이라도 들어 있으면 1건이다. 정적 검사 29개는 위치 수이므로 분모가 다르다. C0는 의도한 노출이며 가상 메시지는 모두 ScriptedLLM에서 끝났다.
- 별도 파생값은 예약 사서함이 잘못 소문자로 변환된 결과 한 종류를 진단용으로 추가 확인했다. 다른 파생 조각 전체를 조사한 결과는 아니다. C6에는 대소문자·길이·기호가 남고 반복 문자가 모양과 우연히 같을 수도 있다.
- C2v에서 7건 모두 변수 선언이 추가됐다. 사용자 메시지에 기존 괄호형 토큰이 9회 남았다. 도메인 길이 사례 1회와 표시 이름 사례 8회다. 주변 기호와 결합된 경우 기존 표현을 유지하는 경로가 있다. 원문 누출이나 복원 실패로 세지 않았다.
- 모든 조건에서 카나리가 정상적으로 실패했고 실제 검사만 비교했다. 한 번에 정답 패치 적용, 미복원·미등록 토큰 0건이었다. 실제 모델이 토큰을 변형하는 상황은 이 측정에서 다루지 않는다. 입력 글자 수는 API 토큰 수와 다르다.

## 6. 실행 환경과 검사 내역

- 네트워크가 차단되고 쓰기 경로가 제한된 Windows 작업 환경이다. 검토한 두 파일을 매번 임시 디렉터리에 복사하고 Python `-I -B`, 최소 환경 변수, pytest 플러그인 자동 로드 해제, 실행 시간 제한을 적용했다. 기존 LocalSandbox의 JUnit 명령에는 POSIX 셸 문법이 있어 Windows 검증기에서 pytest 인자를 직접 전달했다. 이 어댑터 자체는 OS 보안 경계를 만들지 않는다.
- Python 3.12.14, pytest 9.2.0, pytest-timeout 2.4.0, Ruff 0.17.7을 사용했다. 전체 배포판을 설치하거나 외부 프로젝트의 초기화 스크립트를 실행하지 않았다.
- 원격 고정 SHA에서 재생성한 31개 파일이 로컬과 일치했다. 원본 바이트를 해시로 확인한 뒤 생성했다. 생성물에는 7개 원본 발췌, 7개 테스트 파일, 7개 정답, 9개 고지와 manifest가 있다.
- 신규 테스트 17개, 마스킹·범례·변수형·기존 평가 관련 테스트 111개가 통과했다. 변경한 Python 파일의 Ruff 검사도 통과했다. 추가 고지 파일 끝 공백 및 검증 기록 연결을 정리한 뒤 관련 검사 8개를 재확인했다. 중복 실행은 합계에 더하지 않았다.
- 네 조건은 검증기에서 기존 평가기의 구성 요소를 사용했다. 별도로 기존 `eval_repair.main()`에 동일한 프로세스 실행기를 주입하고 `--only email_role_typo --mask-mode token_var --llm oracle --k 1`을 확인했다. fixed·structured와 results.json·runs.csv 생성을 확인했고 이 점검은 28회 집계에서 제외했다.
- **Docker 미확인**. Docker 실행 파일과 사용 가능한 Linux 환경이 없었다. 전체 CI, Docker 권한·네트워크 제한, 실제 LLM 실행은 확인하지 않았다. [재현 명령](../benchmarks/repair/kvalue_v3/README.md)을 제공한다.

## 7. 실제 모델 실험의 예상 비용

기존 실험과 비교할 한 모델을 가정했다. [OpenRouter의 Claude Haiku 5.5 공개 가격](https://openrouter.ai/anthropic/claude-haiku-5.5)은 2026-12-15 조회 기준 100만 토큰당 입력 $0.10, 출력 $0.50이다. 모델을 호출해 측정한 단가는 아니다.

| 가정 | 호출 횟수 | 입력 / 출력 토큰 합계 | 예상 USD |
|---|---:|---:|---:|
| 7버그 × 4조건 × 3반복, 모두 첫 시도 종료 | 84 | 168,000 / 84,000 | $0.0588 |
| 같은 구성, 매번 3시도 | 252 | 504,000 / 252,000 | $0.1764 |

호출당 입력 2,000·출력 1,000토큰을 가정했다. 이 범위는 비용 상한이 아니다. 재시도 이력, 출력과 추론 길이, 제공사·가격 변동과 수수료에 따라 실제 청구액이 달라진다. 본실험 직전 다시 확인한다. 이번 비용은 $0이다.

## 8. 한계와 다음 단계

1. Linux Docker에서 같은 테스트와 네 조건의 oracle을 실행하고 이미지 digest를 남긴다. Windows 결과와 테스트 ID가 다르면 모델 평가를 보류하고 차이를 먼저 조사한다.
2. 실제 모델 전송 단계에 정답 원문 기준 집계를 붙이고 요청 원문 없이 보관한다. 기존 결과 파일의 pass@1은 재시도를 포함한 실행 성공률이다. 첫 시도와 최종 성공을 분리하고, 버그별로 반복을 평균한 뒤 짝 비교한다. [사전 등록](prereg/2026-12-15-kvalue-v3.md)에 오류·누락 및 불리한 결과의 보고 기준을 고정했다.
3. 별도 승인 후에만 유료 평가를 진행한다. 원자료를 `bug_id × condition × repetition`으로 연결해 첫 시도, 최종 성공, 시도, 시간, 토큰, 비용, 노출 및 복원을 표시한다. oracle 데이터는 별도 화면이나 명시적으로 구분된 필터에서 확인한다.
4. 이메일 5개·카드 2개로 표본이 작다. 기존과 유사한 3개를 제외하면 4개가 모두 이메일이다. 별도 표본에서는 보류한 Verve와 IP, 한국 전화번호 사례를 더 찾고 재검증한다. 현재 표본이나 C6 기본 설정을 결과에 따라 바꾸지 않는다.

## 9. 팀 공유문

> 외부 공개 프로젝트 4개에서 실제 수정된 버그 7건을 고정했고, 수정 전 9개 검사 실패와 수정 후 23개 전부 통과를 확인했습니다. 원인 입력 9개를 모두 탐지했고 RFC 절 번호 오탐 1개도 남겼습니다. 네 조건의 정답 패치 검증 28회가 모두 통과했습니다. Docker와 실제 모델 평가는 남아 있어 C6 또는 C2v 성능 결론은 아직 없습니다.
