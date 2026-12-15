# v3 평가와 대시보드 계약

**5단계** · [현행 실행·승인 절차](../kvalue_v3_phase5_report.md) · [종료 사유 추가 등록](../prereg/2026-12-16-kvalue-v3-finish.md) · [독립 검사](../../scripts/check_kvalue_v3_provider.py) · [본실험](../../scripts/run_kvalue_v3.py)

[4단계 검증](../kvalue_v3_phase4_report.md)과 [기존 사전등록](../prereg/2026-12-16-kvalue-v3-live.md)을 이어받는다. 호환성 검사는 별도 실험이며 기본 명령은 미승인 템플릿만 출력한다. 본실험 첫 슬롯은 연결 테스트에 쓰지 않는다.

기본 명령 `python scripts/run_kvalue_v3.py`는 비용 상한과 설정만 출력한다. 합성 `new`와 `resume`은 `--simulate`와 명시한 DB를 쓰고, 실모델은 승인 파일과 영속 Linux 호스트에서만 동작한다. 아래 오프라인 CLI의 미리보기 DB와 두 실행기의 장부는 호환되지 않는다. 특히 아래의 미리보기 재개 명령을 모델 실험에 사용하지 않는다.

[2단계 검증 보고서](../kvalue_v3_phase2_report.md) · [3단계 Linux 검증](../kvalue_v3_phase3_report.md) · [기존 사전 등록](../prereg/2026-12-15-kvalue-v3.md) · [추가 평가 계획](../prereg/2026-12-15-kvalue-v3-hidden.md) · [통신 장애와 분모](../prereg/2026-12-16-kvalue-v3-infra.md)

## 실행 절차

저장소 루트에서 프로젝트의 개발 의존성을 설치한 가상 환경을 쓴다. 이번 Windows 검증은 CPython 3.12.14, Pydantic 2.14.4, pytest 9.2.0에서 했다. [전용 CLI](../../scripts/eval_kvalue_v3.py)에는 모델 연결, 유료 실행, 키 입력 옵션이 없다.

```sh
python scripts/eval_kvalue_v3.py plan --out eval_out/v3/plan.json
python scripts/eval_kvalue_v3.py dry-run --state eval_out/v3/preview.sqlite --out eval_out/v3/preview.json
python scripts/eval_kvalue_v3.py progress --state eval_out/v3/preview.sqlite --out eval_out/v3/progress.json
python scripts/eval_kvalue_v3.py schema --out eval_out/v3/results.schema.json
python scripts/eval_kvalue_v3.py analyze --input docs/kvalue_v3/synthetic.json --out eval_out/v3/synthetic-analysis.json
python -m pytest tests/test_v3_plan.py tests/test_v3_stats.py tests/test_v3_evaluation.py tests/test_v3_workflow.py
```

- `plan`은 manifest 순서로 7개 × 3회 × 4조건을 열거한다. `session_id`는 재개용 슬롯 ID다. 수리 시 기존 에이전트가 독립적인 세션과 TokenVault를 만든다.
- `dry-run`은 슬롯마다 공개 파일과 고정된 모의 로그로 첫 요청을 조립하고 로컬 마스킹을 한 번 점검한다. 전송·테스트·수리는 수행하지 않는다. `progress`는 읽기 전용이다. 둘 다 `rows` 배열과 상태 집계를 쓴다. 같은 DB에 같은 명령을 다시 실행하면 선점된 슬롯을 건너뛴다.
- `missing_sessions`는 아직 시작하지 않은 슬롯이다. `uncertain_sessions`는 실행 직전 SQLite 선점 후 결과 확정 기록이 없는 슬롯이다. 동시 작업 중일 수도 있다. `completed`에는 정상적으로 끝난 실패와 차단도 포함한다. `infra_errors`는 수리 단계에서 판정할 수 없었던 행이다. `hidden_infra_errors`는 공개 성공에 딸린 별도 검증 장애 수이므로 합계에 다시 더하지 않는다.
- 하나의 로컬 DB를 유지한다. 실험 ID와 순서가 포함된 계획의 해시를 대조하고, 실행 전에 기본 키를 먼저 커밋한다. 장애·불확실 상태를 자동 재전송하지 않는다. 새 DB 생성, 사본 간 동기화, 외부 과금과 로컬 커밋 사이의 원자성은 보장할 수 없다. 향후 과금 여부가 불명확한 슬롯은 제공사 내역과 대조해야 한다.

## Linux Docker 확인 절차

[전용 워크플로](../../.github/workflows/kvalue-v3.yml)는 `feat/kvalue-v3-external-benchmark` 브랜치의 관련 경로 push에서 5단계 회귀 테스트, 모의 호환성 검사, Docker 격리·장부 잠금과 미승인 템플릿을 확인한다. 3·4단계는 수동 선택으로 분리했다. 보고서만 바뀌는 push는 제외한다. Linux amd64와 별도 가상 환경을 사용한다. 원본 `eval.yml`은 사용하지 않는다. 빌드·설치에는 패키지 저장소 접근이 필요하며 테스트 컨테이너는 네트워크를 차단한다.

```sh
python -m pip install --require-hashes --only-binary=:all: -r docker/v3-host.lock
python -m pip check
docker build --platform linux/amd64 -f docker/v3.Dockerfile -t secure-autofix-sandbox:py312 docker
export PYTHONPATH=src
python scripts/validate_kvalue_v3.py --oracle --out eval_out/v3/oracle.json
python scripts/eval_kvalue_v3.py verify --runner docker --out eval_out/v3/hidden.json
GITHUB_SHA="$(git rev-parse HEAD)" python docker/v3_report.py "$(docker image inspect --format '{{.Id}}' secure-autofix-sandbox:py312)"
```

마지막 단계가 성공하면 `eval_out/v3/summary.json`에 이미지 ID, 베이스 이미지 digest, 커밋, 조건별 oracle과 별도 검사 집계만 남긴다. Windows의 `verify --runner process`는 검토한 고정 코드와 네트워크가 제한된 호스트에서만 쓰는 점검용이다. 자체 OS 격리가 없으므로 임의 모델 패치를 실행하는 용도로 사용하지 않는다.

## 결과 데이터

[JSON Schema](results.schema.json)는 Draft 2020-12 형식의 배열이다. 각 실행 행은 `#/$defs/Row`다. [예시 배열](synthetic.json)은 두 행 모두 `synthetic=true`이며 임의의 토큰 수, 시간, 단가를 사용했다. `analyze`는 배열을 입력받아 [엄격한 검증기](../../scripts/kvalue_v3/records.py)로 필드와 합계, 상태 간 일관성까지 확인한다. 식별 키는 `experiment_id`, `bug_id`, `condition`, `repetition`의 조합이다.

| 필드 | 의미 |
|---|---|
| `kind`, `synthetic`, `model`, `provider` | 모의 점검, 합성 예시, 모델 결과를 구분한다. 제공사는 확인된 경우에만 SHA-256 앞 16자에 접두사를 붙여 비교한다. |
| `status`, `verification_status`, `public_test_result` | 수리 상태, JUnit 구조화 여부, 공개 판정이다. 인프라 오류는 `unverified`다. |
| `first_attempt_success`, `final_success`, `repair_attempts` | structured인 fixed 행의 시도 수가 각각 1회, 1~3회인지 구분한다. 기존 `pass@1`은 재시도를 포함하므로 첫 시도 성공으로 변환할 수 없다. |
| `api_requests`, `valid_responses`, `uncertain_requests` | 호출 시도, 정상 수신한 텍스트, 과금 불확실 요청 수다. 오답도 정상 응답 수에 포함한다. 비용만 빠진 유효한 응답은 정상 수신과 과금 불확실에 모두 표시한다. 전송 전 차단과 미리보기는 세 항목에서 제외한다. |
| `hidden_test_result`, `hidden_test_success`, `public_pass_hidden_fail` | 공개 합격 후 별도 검사 결과, 성공 여부, 명시적인 실패가 확인된 과적합 의심 여부다. 미실행과 장애는 성공 여부가 null이다. |
| `execution_time` | 기준 검사부터 공개 수리 종료까지의 초 단위 경과 시간이다. 별도 채점 시간을 제외한다. |
| `requests[].outcome` | `returned`, `length`, `content_filter`, `call_error`는 전송 시도다. 앞의 세 경우는 각각 정상 텍스트, 출력 제한, 제공사 정책 차단이다. 전송 전 `gateway_block`과 `preview`는 전송 건수에서 제외한다. |
| `requests[].finish_reason` | `stop`, `length`, `content_filter`, `error`, `tool_calls`, 문자열 `null`·`missing`·`unknown`만 기록한다. 단일 choice 자체가 없으면 JSON null이다. 예전 자료에서는 필드가 없을 수 있다. |
| `exposure_metrics` | 요청별 정답 원문 존재 수, C0 의도 공개, 마스킹 잔존, 파생 탐침 일치 수, C2v 미변환 토큰 수, C6 범례 줄 수, 게이트웨이 차단 수다. |
| `masking_metrics` | 복원 후 남은 토큰, 그중 패치 안에 남은 토큰, 미등록 토큰, 중복을 뺀 복원 실패 수다. 정적 위치별 TP·FN·FP는 [기존 자료](../prereg/results/2026-12-15-kvalue-v3/oracle.json)의 `bugs[bug_id].masking`에 한 번만 집계한다. |
| `token_usage`, `cost` | 입력·출력·추론 토큰을 구분한다. 예상 USD는 입력과 출력에 각 백만 토큰당 단가를 곱해 합산하고 백만으로 나눈다. 추론은 별도로 더하지 않는다. 누락된 항목 및 그 값이 필요한 합계·평균·비용은 null이다. |
| `requests[].actual_cost`, `cost.actual_cost`, `requests[].billing_uncertain` | 응답이 보고한 USD, 모든 요청의 보고액이 있을 때만 집계한 USD, 요청별 과금 불확실 표시다. 이전 자료에서 생략한 값은 미측정이다. 합성 응답의 보고액도 가상 수치다. |

전용 실행기의 `summary.json`은 별도 장부 요약이다. `requests`에는 선점·정산·불확실 상태와 금액, `rows`에는 위 형식의 결과가 있다. 장부의 `*_nusd`는 10⁻⁹달러다. `lost_sessions`는 선점 후 결과가 없는 슬롯이다. 결과가 유실된 호출까지 확인하려면 행 합계와 함께 장부의 지출·선점액을 본다. `analyze`에는 `summary.rows.json` 배열만 넣는다.

5단계의 `research`는 `stats_complete`에 `groups.all.complete`를 반영한다. `complete`는 실모델·종료 사유 검증, 장애·유실·공개 성공 후 Hidden 미판정, 보류·미확정·비용 대조까지 반영한다. `reasons`로 미완료 이유를 확인한다. 합성 실행은 연구 완료가 될 수 없다. 조건별 `output_limits`와 `policy_blocks`는 가용 분모에 남는다.

실행 파일에 프롬프트·응답·패치·로그·오류 본문·인증정보를 추가할 수 없다. `dry_run`과 oracle은 분석 입력에서 거부한다. 합성과 모델, 다른 제공사와 다른 실험의 혼합도 거부한다. 호출 오류나 빈 응답이면 해당 수리를 즉시 중단한다. 결과가 불명확한 호출은 재전송하지 않는다. 2단계 행을 읽을 때는 요청 목록에서 새 카운터를 재구성한다. 통신 장애를 포함한 행은 후속 성공 여부와 무관하게 `infra_error`로 분류한다.

`analyze`의 `groups`에는 전체, 신규 유형, 팀 단독 회귀 제외 집단이 있다. 조건별 `rates`에는 기존 관측 건수와 양성 건수, 관측 버그 동일 가중 평균, 계획 분모 비율을 유지한다. `run_rates`는 별도 실행 단위 통계다. 공개 성공·두 검사 동시 성공·공개 통과 후 Hidden 실패는 각 조건의 전체 기록 행을 분모로 사용한다. `hidden_failure_given_public_pass`는 공개 통과 후 Hidden 판정이 나온 행만 분모로 쓴다. 각 비율에는 분자·분모를 함께 제공하며 분모가 0이면 null이다. `comparisons`는 버그별 차이와 부호검정, `resources`는 실패를 포함한 사용량과 시간을 제공한다. 공개 블록이나 공개 합격 후 Hidden 판정이 불완전하면 주 판정은 null이다.
