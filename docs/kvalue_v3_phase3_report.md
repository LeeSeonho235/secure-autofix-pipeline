# Secure AutoFix Pipeline · kvalue_v3 3단계 실증 검증 보고서

2026-12-16 KST · [원격 개발 브랜치](https://github.com/LeeSeonho235/secure-autofix-pipeline/tree/feat/kvalue-v3-external-benchmark) · [진행 상황](kvalue_v3_progress.md)

**GitHub Actions의 Linux Docker 검증이 첫 실행에서 성공했다.** 실제 artifact를 내려받아 ZIP과 내부 JSON의 해시, 커밋, 이미지 ID, 조건별 집계를 대조했다. 공개 oracle 28건, 정답 Hidden Test 35개, 대조 패치의 공개 검사 23개와 오답 검출 7건 모두 Windows 기록과 일치했다. 유료 모델 요청은 0회다. 모델의 복구 성능과 RQ1~4는 아직 측정하지 않았다.

## 1. 검증 이력

| 항목 | 실제 기록 |
|---|---|
| 저장소와 브랜치 | `LeeSeonho235/secure-autofix-pipeline` · `feat/kvalue-v3-external-benchmark` |
| 원격 push | 원격에 없던 개발 브랜치를 일반 push로 생성했다. main과 다른 브랜치는 변경하지 않았다. |
| 실제 검증 커밋 | [9faf08a4ab5106bad16d5fb9df5adaef8e9f5517](https://github.com/LeeSeonho235/secure-autofix-pipeline/commit/9faf08a4ab5106bad16d5fb9df5adaef8e9f5517) |
| 워크플로 | [.github/workflows/kvalue-v3.yml](../.github/workflows/kvalue-v3.yml) · push 이벤트 |
| 실행 | [Run 49579121998](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49579121998) · 실행 번호 1 · 시도 1 · completed / success |
| Job | [verify 152665307036](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49579121998/job/152665307036) · Ubuntu 24.04 · 2026-12-16 00:41:07~00:42:15 KST · 68초 |
| 실행 환경 | Linux amd64 · Python 3.12.14 · DockerSandbox 120초 · 테스트 컨테이너 네트워크 차단 |
| 실제 이미지 ID | `sha256:f69bdb08b626adc4a2a238ae011c4fc56d5d7b38c78d37017a996f452d60d7dd` |
| 고정 베이스 이미지 | `python:3.12.14-slim-bookworm@sha256:392307d22300de8b5986851a12d9176dfc0fc073e65bf6523ebd7dcbeb23564e` |

이 보고서와 검증 기록은 위 실행이 끝난 뒤 별도 커밋에 추가했다. 해당 커밋은 `git log -1 --format=%H -- docs/kvalue_v3_phase3_report.md`로 조회할 수 있다. 코드의 재현 기준은 표에 적힌 실제 검증 SHA다.

## 2. API 장애 판정 수정

[수정 판정 기준](prereg/2026-12-16-kvalue-v3-infra.md)을 별도 등록했다. 기존 두 사전등록과 평가 표본, 공개 검사, Hidden Test, 정답 원자료 및 팀원의 마스킹·샌드박스 코드는 유지했다.

- [telemetry.py](../scripts/kvalue_v3/telemetry.py)는 호출 예외·빈 응답이 발생하면 요청 메타데이터만 기록하고 수리 루프를 종료한다. 기존 에이전트가 재시도 대상으로 잡는 예외와 구분했다. 과금 여부를 확인할 수 없는 호출은 자동 재전송하지 않는다.
- [runner.py](../scripts/kvalue_v3/runner.py)는 통신 오류를 최종 패치 상태보다 먼저 판정한다. 후속 성공·실패가 있는 과거 이력도 일관되게 처리한다.
- [records.py](../scripts/kvalue_v3/records.py)와 [배열 스키마](kvalue_v3/results.schema.json)는 수리 시도 이외에 `api_requests`, `valid_responses`, `uncertain_requests`를 구분한다. 정상 텍스트 응답은 오답도 포함한다. 차단과 미리보기는 API 호출에 포함하지 않는다. 2단계 형식은 읽을 때 요청 내역으로 새 값을 계산한다. 기존 파일을 다시 저장하지 않는다.
- [stats.py](../scripts/kvalue_v3/stats.py)는 통신 오류가 있는 행을 가용 결과에서 제외하고 계획 분모에서는 실패로 센다. 공개 관측이 불완전하거나 공개 합격 뒤 Hidden 판정이 누락되면 확증 판정을 보류한다.

### 합성 회귀 검증

수정 전 공개용 이력의 내용이 2단계 원본과 일치함을 확인한 뒤, 같은 모의 시간 초과 뒤에 성공 응답과 실패 응답을 각각 연결해 비대칭을 재현했다. 변경 후에는 실제 재전송 차단과 과거 이력의 판정을 구분해 시험했다.

| 합성 사례 | 판정 결과 |
|---|---|
| 통신 실패 → 수리 성공 | 종전 `fixed`에서 `infra_error`로 정정했다. 과거 이력 재생은 요청 2회, 정상 수신 1회다. |
| 통신 실패 → 수리 실패 | 종전과 같은 `infra_error`다. 과거 이력 재생은 요청 3회, 정상 수신 2회다. |
| 정상 오답 → 수리 성공 | `fixed`, 첫 시도 실패, 최종 성공이다. 두 응답 모두 정상 수신했다. |
| 모든 호출 실패 | 과거 3회 실패 이력은 정상 응답 0건이다. 새 실행은 첫 실패에서 종료해 요청 1회, 불확실 1회다. |
| 게이트웨이 차단 | `blocked`, 요청 0회, 정상 응답 0회다. |
| Hidden 실행 장애 | 공개 성공을 보존한다. Hidden 성공 여부는 null이며 일반적인 실패로 세지 않는다. |
| 정상 첫 시도 성공 | 정상 응답 1회, structured로 첫 시도와 최종 성공, Hidden 통과를 확인했다. |

신규 실행에서는 첫 통신 장애 뒤의 모의 응답이 정답이든 오답이든 요청 1회로 종료했다. 사용량이 불완전한 행의 전체 예상 비용은 null이다.

## 3. 통계 분모

기존 `rates.available`과 `rates.planned`를 유지하고 `run_rates`에 분자와 분모를 명시했다. 아래 수치는 **합성 단위 테스트**의 예시다. 공개 통과 2개 중 Hidden 통과 1개, Hidden 실패 1개, 공개 실패 1개로 구성했다.

| 지표 | 예시 분수 | 예시 비율 |
|---|---:|---:|
| 전체 기록 실행 중 공개 성공 | 2/3 | 66.7% |
| 전체 기록 실행 중 공개·Hidden 동시 성공 | 1/3 | 33.3% |
| 전체 기록 실행 중 공개 성공 후 Hidden 실패 | 1/3 | 33.3% |
| 공개 성공 및 Hidden 판정 가능 패치 중 Hidden 실패 | 1/2 | 50.0% |

전체 기록 실행은 차단·인프라 오류를 포함하며 결과가 없는 슬롯은 별도로 보고한다. 마지막 분모에서 Hidden 장애와 미실행을 제외한다. 분모가 0이면 null이다. 실행별 기술 통계와 별도로 기존 버그 단위 평균, 양측 정확 부호검정, Holm 보정, 7·4·6건 집단을 유지했다.

## 4. 로컬 검증과 원격 실행 과정

| 검사 | 결과 |
|---|---|
| [평가 회귀](../tests/test_v3_evaluation.py) | 34개 통과 |
| [합성 통계](../tests/test_v3_stats.py) | 30개 통과 |
| [워크플로 및 결과 검증기](../tests/test_v3_workflow.py) | 26개 통과 |
| [중단·재개](../tests/test_v3_plan.py) | 해당 회귀 1개 통과 |
| 합계 | 서로 다른 91개 통과. 변경 영역 Ruff, 셸 구문 5개, 합성 JSON 분석, Git 공백 검사 통과 |

빈 문자열을 반환하던 기존 사용량 단위 테스트가 새 통신 장애 규칙으로 실패했다. 사용량 누락과 빈 응답을 독립적으로 검증하도록 정상 텍스트를 반환하는 모의 응답으로 정정하고, 빈 응답 중단 테스트를 별도로 두었다. 최초 push 전 원격 브랜치가 없는 경우 PowerShell 비교에서 null 처리 경고가 발생했다. 기존 원격 조회·dry-run 및 실제 push 결과가 모두 신규 브랜치 생성을 확인했다. 후속 push는 원격 SHA를 명시해 검사한다.

검증 브랜치에만 push 트리거를 추가했고 수동 실행도 유지했다. 코드·검사·워크플로·Docker 파일·Windows 비교 원장은 경로 필터에 포함한다. 보고서와 Linux 결과 보관 경로는 제외한다. 기존 CI의 push 조건은 main이고 demo·live-demo·eval은 수동 전용임을 확인했다. 콘텐츠 읽기 권한, 자격 증명 비보관, 고정 Actions SHA, 이미지 digest, Python 및 [호스트](../docker/v3-host.lock)·[컨테이너](../docker/v3-tests.lock) 패키지 버전과 해시를 유지했다.

GitHub의 준비, 체크아웃, Python 설정, 잠금 의존성 설치, Docker 빌드, oracle 검사, Hidden 검사, 결과 검증·해시 생성, artifact 업로드와 정리 단계가 모두 성공했다. [단계별 기록](prereg/results/2026-12-16-kvalue-v3-linux-docker/run.json)에 원격 식별자와 상태를 보관했다. 한 번 조회한 REST 응답에 초기 진행 상태가 남아 있어 Job과 캐시를 배제한 Run 응답을 대조해 두 결과 모두 완료·성공임을 확인했다. 원격 실패·자동 수정·재실행은 각각 0회다.

초기 로컬 복제본이 main만 가져오도록 설정되어 있어 첫 push 뒤에도 로컬에서 upstream SHA를 조회할 수 없었다. 지정 개발 브랜치의 fetch 항목만 이 복제본에 추가하고 원격 추적 SHA와 실제 검증 SHA가 같은지 확인했다. 원격 저장소 설정은 변경하지 않았다.

## 5. artifact 실물 확인

[GitHub artifact 16897524271](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49579121998/artifacts/16897524271)의 이름은 `kvalue-v3-verification`이다. GitHub에 표시된 만료 예정 시각은 2026-12-30 00:42:12 KST다. 만료 후에도 [다운로드한 summary.json 원본](prereg/results/2026-12-16-kvalue-v3-linux-docker/summary.json)을 확인할 수 있다.

| 검증 대상 | 결과 |
|---|---|
| ZIP | 748바이트, GitHub artifact digest와 일치 |
| ZIP SHA-256 | `9c9c0c359863d029200db857f5174697b9ce957954db58f62bd6278ad8654533` |
| 내부 파일 | `summary.json` 한 개, 1,383바이트, Job의 sha256sum과 일치 |
| JSON SHA-256 | `5be2567be86c1c0de880b1e1018bf3b4eeb4abc721ced838fbdf6498cd474dec` |
| 출처 | `runner=docker`, `synthetic=false`, `kind=verification` |
| 독립 대조 | push SHA, Run·Job의 head SHA, artifact 메타데이터와 내부 commit 일치. 이미지 ID는 빌드 로그, 베이스 digest는 Dockerfile과 일치 |

[집계 검증기](../docker/v3_report.py)는 Windows process 결과와 합성 표시가 있는 입력을 거부한다. 공개 검사 전후의 ID·판정, 마스킹·복원, 별도 검사 수, 대조 패치별 공개 통과·실패 수를 확인한다. Windows 결과는 비교용으로만 사용하며 누락된 Linux 값을 채우지 않는다. 원문 프롬프트·모델 응답·인증정보·전체 로그를 저장하지 않았다.

## 6. Windows와 Linux 비교

[Windows oracle](prereg/results/2026-12-15-kvalue-v3/oracle.json)과 [Windows Hidden](prereg/results/2026-12-15-kvalue-v3-hidden/hidden.json)을 기존 경로에 유지했다. 별도로 내려받은 Linux 집계를 로컬에서 다시 대조했다.

| 검사 | Windows process | Linux Docker |
|---|---:|---:|
| C0 oracle | 7/7 | 7/7 |
| C2 oracle | 7/7 | 7/7 |
| C2v oracle | 7/7 | 7/7 |
| C6 oracle | 7/7 | 7/7 |
| 공개 oracle 전체 | 28/28 | 28/28 |
| 정답 패치 Hidden | 35/35 | 35/35 |
| 불완전 패치 공개 | 23/23 | 23/23 |
| 불완전 패치 검출 | 7/7 | 7/7 |
| 불완전 패치의 Hidden 실패 수 | 9 | 9 |

| 대조 패치 | Windows 실패 | Linux 실패 |
|---|---:|---:|
| `pydantic_luhn_carry` | 2 | 2 |
| `email_role_typo` | 1 | 1 |
| `email_domain_length` | 1 | 1 |
| `pydantic_name_email_quote` | 2 | 2 |
| `mastercard_bin_overmatch` | 1 | 1 |
| `email_local_64_octets` | 1 | 1 |
| `domain_label_63` | 1 | 1 |

`grading_match=true`이고 비교한 집계 필드의 차이가 없었다. 두 환경 모두 oracle에서 C2v 괄호형 토큰 9개와 C0 파생 탐침 1건을 관측했다. C0는 가상 원문을 의도적으로 공개하는 조건이며, 실제 제공사로 전송하지 않았다. 2단계의 별도 dry-run은 고정된 모의 로그를 사용했으므로 그 결과와 합산하지 않는다.

## 7. 공개 이력과 커밋 대응

초기 원격 main은 `488816d`이고 대상 브랜치는 없었다. push 전에 기존 8개 커밋의 파일과 메타데이터를 검사했다. 작성자·커미터의 개인 주소를 공개하지 않기 위해 원래 이력은 로컬 `refs/local-backups/kvalue-v3-prepublish`에 보존했다. 동일 GitHub 계정의 공개용 noreply 주소를 사용한 이력을 만들고 8개 각각의 트리와 메시지, 순서를 대조했다. 사전등록 원문에는 원래 SHA가 남아 있다. 이미 게시된 이력은 덮어쓰지 않았다.

| 기존 로컬 SHA | 게시 SHA | 내용 |
|---|---|---|
| `5d87d834be` | `27f580673e` | 1단계 사전등록 |
| `622af14b35` | `e4316f15ec` | 데이터와 공개 검증 |
| `087bc4ce3d` | `7f9a1074be` | 1단계 보고 |
| `3bbe230f35` | `766ee2b901` | Hidden 검사 고정 |
| `beb4fd82c7` | `eb7d6d8395` | 계획과 분석 |
| `99da627916` | `a834d3d80d` | 검증 전용 평가기 |
| `3714f8327f` | `a3226930d7` | 초기 Linux 워크플로 |
| `5a203b8c6c` | `0eb0101e66` | 2단계 보고 |

3단계는 `158a0ae` 판정 기준, `bfd2f07` 통신 오류 처리, `3ecf7b9` 분모 개선, `9faf08a` Linux 검증 순으로 커밋했다. 가상환경, 캐시, SQLite, 임시 로그, ZIP, 개인 키와 인증정보는 추적 대상에서 제외했다. 로컬 Git의 영구 사용자 설정은 변경하지 않았다.

## 8. 비용과 4단계 준비 상태

- 유료 LLM 요청 0회, OpenRouter 크레딧 소비 0, 모델 지출 0달러다. 공개 저장소의 표준 Ubuntu runner는 [GitHub 과금 안내](https://docs.github.com/en/billing/concepts/product-billing/github-actions)에 따라 무료다. 계정 전체 청구서는 조회하지 않았다.
- Linux Docker 사전 점검은 완료됐다. 정답과 사전에 설계한 오답을 사용한 검사이므로 일반적인 모델 복구율, 오답 검출률 또는 C6 효과를 추정할 수 없다. 저장소 공개에 따른 코드 암기, 이메일·카드 중심 7건의 작은 표본, Hidden의 제한된 입력 범위가 남는다.
- 실제 84개 실험은 실행하지 않았다. 제공사·모델 버전과 단가, 과금 상한, 코드 SHA와 이미지 고정, 별도 승인, 전용 실행 진입점과 체크포인트 연결이 남는다. 불확실한 호출은 제공사 내역을 확인하기 전 재전송하지 않는다. 최초 84슬롯, 최대 252시도의 설계는 유지한다.

**팀 공유용 요약**

개발 브랜치에서 통신 장애 판정과 Hidden 실패율 분모를 수정했다. GitHub Actions Linux Docker에서 공개 oracle 28건과 정답 Hidden 35개가 모두 통과했고, 공개 23개 검사를 통과한 오답 7개를 모두 검출했다. 다운로드한 artifact의 해시와 Windows 기록까지 대조했다. 실제 모델 비교와 비용 집행은 다음 단계다.
