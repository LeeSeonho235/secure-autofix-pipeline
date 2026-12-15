# Secure AutoFix Pipeline · kvalue_v3 4단계 검증 보고서

2026-12-16 KST · [개발 브랜치](https://github.com/LeeSeonho235/secure-autofix-pipeline/tree/feat/kvalue-v3-external-benchmark) · [진행 상황](kvalue_v3_progress.md) · [실험 전 추가 등록](prereg/2026-12-16-kvalue-v3-live.md)

**실제 모델 요청 0회, OpenRouter 지출 0달러다.** 합성 실험에서 84개 슬롯을 완료했고 러너를 바꾼 뒤에도 저장된 17개 슬롯을 재사용했다. 완료 DB에 다시 재개 명령을 내리자 84개를 그대로 읽었고 새 요청은 없었다. [최종 Actions 검증](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49589044789)에서 대표 수리 3건은 실제 Linux Docker로 채점했다. 모든 점수와 비용 응답은 합성 자료다. 실모델 성능과 RQ1~4는 미측정이다.

## 실행기와 고정 조건

[기존 오프라인 CLI](../scripts/eval_kvalue_v3.py)를 유지하고 [실험 전용 CLI](../scripts/run_kvalue_v3.py)를 추가했다. 인수가 없으면 설정과 상한만 출력한다. 합성 실행은 `--simulate`와 가상 1달러를 사용한다. 유료 모드는 `--live`, 별도 승인 파일, 같은 영속 호스트와 대화형 키 입력을 요구한다. GitHub Actions와 CI에서는 유료 모드를 거부한다.

- 기존 [계획](../scripts/kvalue_v3/plan.py)과 [주 평가 등록](prereg/2026-12-15-kvalue-v3.md)을 적용한다. 공개 가상 입력 7건에 C0 원문, C2 마스킹 토큰, C2v 변수형 토큰, C6 모양·길이 범례를 적용한다. 반복 시작 순서는 C0, C2, C2v다. 독립 세션 84개, 세션당 최대 3회, 전체 최대 252회다.
- [실행기](../scripts/kvalue_v3/runner.py)는 고정 해시와 기준 JUnit을 확인한다. 공개 수리가 끝나면 structured로 합격한 최종 파일만 [별도 공간](../scripts/kvalue_v3/hidden.py)에서 채점한다. Hidden 결과를 모델에 전달하거나 재시도에 쓰지 않는다. 대역 검사·추가 주석·NER는 끈 상태를 유지한다. 기존 데이터·Hidden·마스킹·샌드박스·`eval.yml`에는 변경이 없다.
- [팀원 실험](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49504196198)의 C2·C2n·C2v·C6 네 Job에 공통으로 OpenRouter, `anthropic/claude-haiku-5.5`, 실제 응답 제공사 Claude Platform on AWS, 빈 `extra_body`, 최대 3시도가 기록돼 있다. 기존 클라이언트의 temperature 0.1, HTTP 120초, 추론 기본값을 유지한다. 팀원 실험과 이번 v3는 표본과 조건 구성이 다르다.
- [전용 클라이언트](../scripts/kvalue_v3/openrouter.py)는 [공식 제공사 식별자](https://openrouter.ai/provider/claude-on-aws) `claude-on-aws`를 `only`와 `order`에 단독 지정하고 `allow_fallbacks=false`로 고정한다. [가격 필터](https://openrouter.ai/docs/guides/routing/provider-selection)는 백만 입력·출력 토큰당 0.10·0.50달러, 별도 요청 단가 0으로 제한한다. 임의 본문·모델 덮어쓰기·리디렉션·HTTP 자동 재시도는 금지한다. HTTP 동작별 제한 외에 Linux에서는 전체 요청에 120초 경과 제한을 둔다.
- 응답마다 모델 ID와 제공사 표시명을 정확히 대조한다. 불일치 또는 누락 시 해당 패치를 폐기하고 실험을 중단한다. 일치 여부를 장부에, 확인한 제공사의 축약 해시를 모델 행에 기록한다. 모델 별칭 뒤의 가중치 버전까지 확인할 수는 없다. 이번 검증은 모의 전송으로 진행해 실 API의 응답 형식과 가용성은 미확인이다.

## 비용 산정과 차단

[공식 모델 페이지](https://openrouter.ai/anthropic/claude-haiku-5.5)의 2026-12-16 확인 가격을 사용했다. [기존 가정](kvalue_v3_report.md)과 제한을 적용한 경우를 분리한다.

| 계산 기준 | 1회 입력 / 출력 | 1회 USD | 84회 USD | 252회 USD |
|---|---:|---:|---:|---:|
| 기존 추정 시나리오 | 2,000 / 1,000 | 0.0007 | 0.0588 | 0.1764 |
| 설정한 최대 토큰 수 | 32,768 / 8,192 | 0.0073728 | 0.6193152 | 1.8579456 |

추정액은 (입력 × 0.10 + 출력 × 0.50) / 1,000,000달러다. 출력에 포함된 추론 토큰을 다시 더하지 않는다. 최종 messages를 공백 없는 UTF-8 JSON으로 직렬화한 바이트 수에 1,024를 더해 입력 상한을 검사한다. 프롬프트를 자르지 않고 초과 시 전송 전에 멈춘다. 출력은 `max_tokens=8192`로 제한한다. 입력 검사는 보수적 추정이며 원격 계수와 다를 수 있다. 관측 토큰이 상한을 넘으면 중단한다.

1. 각 호출 직전 새로 계산한 최대 비용 7,372,800 나노달러를 선점한다. 잔여 승인액은 총 승인액에서 확인 지출과 미해결 보류액을 뺀 금액이다. 1나노달러라도 부족하면 요청하지 않는다.
2. [응답 사용량](https://openrouter.ai/docs/cookbook/administration/usage-accounting)의 `usage.cost`를 요청별로 보관하고 장부에서는 10⁻⁹달러 단위로 올림한다. 토큰과 비용이 각각 빠지면 해당 지표와 이에 의존하는 집계만 null이다. 총액을 0으로 채우지 않는다.
3. 미확정 요청은 보고된 비용과 보류액의 합이 적어도 선점액이 되도록 유지한다. 유효한 텍스트에서 비용만 누락돼도 정상 수신 1회와 과금 불확실 1회로 세고 수리는 인프라 오류로 끝낸다. 이 두 카운터는 겹칠 수 있다.
4. 1.8579456달러는 명시한 단가와 토큰 상한의 곱이다. 캐시 정책·추가 요금·토큰 추정 오차까지 포함한 외부 청구 보증액으로 사용할 수 없다. [키 자체의 지출 제한](https://learn.openrouter.ai/courses/guardrails/cap-spend)도 승인 범위 안에서 별도로 설정한다. 보고액이 요청 선점액을 넘으면 지출을 기록하고 일반 재개와 수동 확인 재개를 모두 거부한다.

## 체크포인트와 중복 과금 방지

[실험 장부](../scripts/kvalue_v3/ledger.py)는 전용 SQLite DB와 `.lock`, `.sha256`을 함께 사용한다. 실험 ID는 모델 `v3-model-v1`, 합성 `v3-synthetic-v1`이다. 전체 계획 순서와 실험 ID의 해시, 공개 모델·제공사 설정과 해시, 커밋, 이미지 ID·베이스, 예산을 고정한다. 새 실행은 기존 경로를 덮어쓰지 않으며 재개는 파일을 만들지 않는다.

- 전체 프로세스 수명 동안 독립 SQLite 잠금을 유지한다. 슬롯을 먼저 커밋하고 매 전송 직전에 요청 번호·선점액·상태를 별도로 커밋한다. 응답 정산과 최종 결과 확정은 별도 시점이다. 원문·패치·오류 본문·키를 장부에 넣지 않는다.
- 중단되면 미완료 슬롯과 미확정 요청을 구분한다. 결과 저장이 실패했어도 선점 슬롯은 재전송하지 않는다. 승인된 사람이 공급자 청구 내역과 대조한 뒤 해당 슬롯을 건너뛰도록 확인할 수 있다. 미해결 보류액은 자동 반환하지 않는다. 누락·장애가 남은 블록은 [사전등록한 판정 기준](prereg/2026-12-16-kvalue-v3-infra.md)을 적용한다.
- GitHub 호스팅 러너에서는 합성 DB만 전달한다. 첫 Job의 artifact ID와 DB SHA-256을 별도 Job 출력으로 넘긴다. 새 Job이 빈 디렉터리에서 지정한 ZIP을 받아 해시·메타데이터·스키마를 대조한다. 두 부팅 ID의 해시가 다름을 확인한다. [GitHub의 artifact 검증](https://docs.github.com/en/actions/tutorials/store-and-share-data)은 불일치 경고를 낼 수 있어 내부 DB 검증도 실패 시 즉시 종료하도록 했다.
- 강제 종료 직전의 변경은 artifact에 들어가지 않을 수 있다. 유료 실행의 기준은 단일 영속 Linux 호스트다. 유료 DB의 artifact 가져오기와 Actions 실행을 차단한다. 승인 파일은 최초 시작 때 전용 디렉터리로 옮긴다. DB만 없어져도 `new`와 `resume` 모두 거부한다. DB 커밋과 해시 교체 사이에 종료되면 보수적으로 차단한다. 신뢰하는 저장소 전체를 과거 시점으로 되돌리거나 승인 파일까지 복제한 다른 호스트에서는 로컬 검증만으로 중복을 감지할 수 없다. 이런 경우 복원본에서 실행하지 않고 외부 과금 대조와 별도 복구 검토를 먼저 한다.

## 무과금 통합 검증

| 검사 | 관측 결과 |
|---|---|
| Windows · CPython 3.12.14 | `tests/test_v3_*.py` 194개 통과, Linux 전용 승인 파일 소진 검사 1개 건너뜀. 변경 코드 Ruff와 Git 공백 검사 통과 |
| [최종 Linux 테스트](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49589044789/job/152700962245) | 97개 통과. 로컬의 전송·재개 통합 검사 1개는 아래 실제 Job 쌍으로 검증해 중복 실행을 줄였다. Windows 검사와 중복되므로 합산하지 않는다. |
| [일반 응답과 채점](../tests/test_v3_simulation.py) | 첫 정답 1회, 공개 오답 후 정답 2회, 연속 오답 3회. 공개 통과 후 Hidden 실패와 Hidden 실행 오류 구분. Hidden 뒤에 요청 없음 |
| [통신·비용 장애](../tests/test_v3_router.py) | 시간 초과·429·500·빈 응답·모델/제공사 불일치·비용 누락 시 첫 요청에서 중단, 재개해도 추가 전송 0. 토큰만 없으면 추정 미측정, 보고 비용 보존 |
| [전송 전 차단](../tests/test_v3_live.py) | 입력 초과·예산 부족은 해당 요청 0회. 시간 초과·JUnit 누락/손상으로 공개 검증이 불가능해지면 추가 호출 0회. 로컬 전송 금지 정책에서는 승인 파일 사용 전 거부 |
| [장부 장애](../tests/test_v3_ledger.py) | 프로세스 강제 종료, 결과·정산 저장 실패, 쓰기 잠금 경합, DB·보조 파일 유실, 이전 DB로 교체, 설정·예산·코드·이미지 불일치, 네 번째 호출 차단 확인 |

### 84개 계획과 대표 Docker 사례

[합성 응답](../scripts/kvalue_v3/simulation.py)은 첫 정답, 오답 후 정답, 공개 통과 후 Hidden 실패, 3회 모두 오답, Hidden 장애 순으로 반복한다. 앞 네 경우는 각각 17개, 마지막은 16개다. [집계 검증기](../docker/v3_phase4.py)가 계획 순서, 시도별 비용·상태, 응답과 행, 재개 전후의 동일성을 검사한다.

| 지표 | 84슬롯 합성 JUnit | 대표 3슬롯 실제 Docker + 합성 응답 |
|---|---:|---:|
| 첫 시도 공개 성공 | 50/84 | 2/3 |
| 최종 공개 성공 | 67/84 | 3/3 |
| 공개·Hidden 동시 성공 | 34/84 | 2/3 |
| 공개 통과 후 Hidden 실패 / 전체 | 17/84 | 1/3 |
| Hidden 실패 / 공개 통과 및 Hidden 판정 가능 | 17/51 | 1/3 |
| Hidden 장애 / 미실행 | 16 / 17 | 0 / 0 |
| 모의 요청 / 정상 수신 / 과금 불확실 | 135 / 135 / 0 | 4 / 4 / 0 |
| 입력 / 출력 / 추론 토큰 | 67,500 / 27,000 / 2,700 | 2,000 / 800 / 80 |
| C0 의도 원문 / 다른 조건 원문 잔존 / 파생 탐침 | 103 / 0 / 0 | 2 / 0 / 0 |
| C2v 미변환 / C6 범례 줄 / 복원 실패 | 16 / 130 / 0 | 0 / 0 / 0 |
| 공개 수리 경과 시간 합계 | 1.830380초 | 2.817016초 |
| 토큰 기반 추정 / 합성 응답 보고액 | $0.02025 / $0.2025 | $0.0006 / $0.006 |
| 실제 외부 모델 지출 | **$0** | **$0** |

100만 토큰 단가로 산출한 추정과 응답 보고액이 섞이는 오류를 검출하도록 모의 응답은 매번 입력 500, 출력 200, 추론 20과 가상 비용 0.0015달러를 반환한다. 전체 합성 장부의 잔여액은 0.7975달러다. 장애 주입 테스트와 Docker 대조는 별도 DB를 쓰며 84개 집계에 더하지 않는다.

Docker는 첫 버그 `pydantic_luhn_carry`의 C0 첫 정답, C2 공개 실패 후 정답, C2v 공개 통과 후 Hidden 실패 사례만 채점했다. C6는 84개 합성 계획에서 확인했다. 위 비율은 미리 정한 응답이 예상 경로를 통과했는지 보여준다. Hidden 장애 16건은 실패율 분모에서 제외했다.

### GitHub Actions와 내려받은 증거

[전용 워크플로](../.github/workflows/kvalue-v3.yml)는 지정 개발 브랜치의 관련 경로 push만 자동 검증한다. 3단계 전체 검사는 수동 Job으로 유지해 이번에는 건너뛰었다. [공개 저장소 표준 호스팅 러너](https://docs.github.com/en/actions/how-tos/write-workflows/choose-where-workflows-run/choose-the-runner-for-a-job) Ubuntu 24.04를 사용했다. 계정 청구 내역과 GitHub Secrets는 조회하지 않았다.

| 검증 SHA | 실행 결과와 보관본 |
|---|---|
| `813bbcd9c3918e77aee8ef00776eb04e4885da78` | [최초 실행 49588046975](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49588046975) 성공 · [이력](prereg/results/2026-12-16-kvalue-v3-phase4/run.json) · [합성 집계](prereg/results/2026-12-16-kvalue-v3-phase4/phase4.json) |
| `77120795e1ffd4dbe4dc4b67b52a050a0672a851` | [최종 실행 49589044789](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49589044789) 성공 · [이력과 해시](prereg/results/2026-12-16-kvalue-v3-phase4/recheck/run.json) · [합성 집계 원본](prereg/results/2026-12-16-kvalue-v3-phase4/recheck/phase4.json) |

두 실행 모두 실패한 Job은 없었다. 최초 성공 후 코드 검토에서 공개 검사 장애가 발생해도 추가 요청이 가능하고 로컬 송신 금지를 통신 장애로 집계할 수 있음을 발견했다. 두 경로를 차단하고 회귀 검사 4개를 추가한 뒤 다시 push했다. 검증 결과의 차이는 커밋·호스트·DB 해시·이미지·실행 시간에 한정됐다. 이후 보고서 커밋은 검증 SHA와 구분한다.

- [첫 러너](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49589044789/job/152700962245)가 17개 슬롯, 27회 모의 요청 뒤 일시 정지했다. [두 번째 러너](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49589044789/job/152701412072)가 DB 없는 재개를 거부했고 빈 DB를 만들지 않았다. 로그의 `Checkpoint missing`은 이 음성 대조에서 의도한 결과다. 복원 후 17개를 재사용하고 67개, 모의 요청 108회를 추가했다. 완료 후 재개에서 신규 요청 0회, 84행 파일은 바이트 단위로 일치했다.
- 두 실행의 artifact ZIP을 각각 내려받았다. GitHub digest, 메타데이터의 head SHA, 두 Job의 checkout SHA, 장부와 집계의 커밋을 대조했다. 최종 [DB ZIP](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49589044789/artifacts/16904016378)은 3,466바이트, [집계 ZIP](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49589044789/artifacts/16902719300)은 1,993바이트다. 내부 SQLite의 무결성·17행 스키마·정산 27건·계획과 설정 해시를 확인했다. ZIP과 SQLite는 Git 추적에서 제외했다.
- 최종 내부 DB SHA-256은 `22da1a0f3353754f417622a5fafa6d809cf349b3f089fcf8ad8e6b54493c0fd8`, 집계 원본은 `7cab4a3e9d9f87bfd6d505ee6a9eb8e9b37c2861d1b3bd533a4b3a207466eb23`이다. Job 로그와 같다. Docker 이미지 ID는 `sha256:e3b7298433dca85b88656c2dbe4ddd5eaec79379b51d7825af0843e3ed8cfcbf`다. 베이스 digest는 [고정 Dockerfile](../docker/v3.Dockerfile)과 일치한다.

## 향후 실제 실험 시작 절차

개발 브랜치에만 있는 워크플로는 [기본 브랜치의 수동 실행 버튼 노출 조건](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_dispatch)에 의존하지 않는다. 승인된 운영자가 지정 개발 브랜치의 검증 SHA를 **한 대의 영속 Linux amd64 호스트**에 체크아웃해 아래 CLI를 사용한다. GitHub에 키를 등록할 필요가 없다. push·PR·예약·재실행에서 유료 코드로 자동 진입하는 경로는 없다.

### 1. 과금 없는 준비

아래 명령은 전용 호스트의 새 체크아웃에서 실행한다. Python 3.12.14, Docker, Git과 로컬 영속 파일시스템이 필요하다. Docker 태그의 실제 ID를 검사하고 컨테이너는 그 ID로 시작한다. 새 빌드의 ID는 Actions와 다를 수 있으므로 해당 호스트에서 승인한 ID를 실험 내내 유지한다.

```sh
git clone --single-branch --branch feat/kvalue-v3-external-benchmark https://github.com/LeeSeonho235/secure-autofix-pipeline.git
cd secure-autofix-pipeline
git checkout --detach 77120795e1ffd4dbe4dc4b67b52a050a0672a851
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes --only-binary=:all: -r docker/v3-host.lock
python -m pip check
export PYTHONPATH=src
docker build --platform linux/amd64 -f docker/v3.Dockerfile -t secure-autofix-sandbox:py312 docker
python scripts/run_kvalue_v3.py
mkdir -p eval_out/v3
python scripts/run_kvalue_v3.py dry-run --docker > eval_out/v3/approval-template.json
```

필요하면 다음과 같이 새 합성 DB에서 전송 없이 재개를 확인한다. 경로는 실험별로 분리한다. 처음부터 다시 실행하려고 기존 DB를 지우지 않는다.

```sh
python scripts/run_kvalue_v3.py new --simulate --limit 17 --state eval_out/v3/local.sqlite --out eval_out/v3/local.json
python scripts/run_kvalue_v3.py resume --simulate --state eval_out/v3/local.sqlite --out eval_out/v3/local.json
python scripts/eval_kvalue_v3.py analyze --input eval_out/v3/local.rows.json --out eval_out/v3/local-analysis.json
```

### 2. 실제 지출에 필요한 사용자 설정

1. 별도 승인 전에는 위 준비에서 멈춘다. 새로 승인한 총 USD, 당일 공식 가격, 모델 ID와 제공사, 전송 대상 가상 데이터, 커밋·이미지·계획·설정 해시를 확인한다. 조건이 달라졌으면 먼저 추가 등록하고 다시 검증한다.
2. 해당 실험 전용 OpenRouter 키에 승인액 이내의 한도를 설정하고 자동 초기화·다른 작업과의 공유를 피한다. 직접 제공사 키를 사용하는 BYOK, 추가 플러그인과 별도 요금을 피한다. 송신 정책이 허용하는 환경에서만 실행한다. `EGRESS_MODE=local_only`이면 실행을 거부한다. 임의의 `LLM_EXTRA_BODY`도 받지 않는다.
3. 관리자가 `/var/lib/secure-autofix/kvalue-v3`를 실행자 소유, 권한 0700인 영속 로컬 디렉터리로 준비한다. 기존 실험이 없는지 대조한다. 승인자가 위 템플릿에서 `approved_usd`의 null만 승인한 양수의 십진 **문자열**로 바꿔 해당 디렉터리의 `approval.json`으로 한 번만 제공한다. 소수 아홉 자리까지 허용한다. 키를 파일이나 인자에 넣지 않는다. 템플릿과 합성 예산은 승인으로 사용할 수 없다.
4. 실험을 시작하면 승인 파일이 `v3-model-v1/` 아래로 이동한다. 재개 시 같은 커밋·이미지·승인 파일과 `state.sqlite`, `state.sqlite.lock`, `state.sqlite.sha256`이 필요하다. 실행 중 DB를 복사하거나 동기화하지 않는다. 권한 있는 운영자가 파일과 호스트를 통제해야 하며 로컬 승인 파일은 전자서명이 아니다.

### 3. 승인 후에만 사용하는 유료 명령

신규 실행과 재개 명령은 상황에 맞게 하나씩 사용한다. 키는 실행할 슬롯이 있을 때 터미널에서 숨김 입력한다. 아래 시작 명령은 첫 슬롯까지 진행하고 정상 경계에서 일시 정지한다. 한 슬롯도 최대 3회 과금될 수 있다.

```sh
python scripts/run_kvalue_v3.py new --live --limit 1
```

상태 확인은 전송 없이 같은 장부에서 요약과 행 파일을 다시 내보낸다. 이후 계속할 때만 재개 명령을 사용한다. `--limit N`은 이번 프로세스에서 새로 실행할 슬롯 수다.

```sh
python scripts/run_kvalue_v3.py status --live
python scripts/run_kvalue_v3.py resume --live
```

- `manual`, `public_infra`, `preflight`는 원인 확인 후 일반 재개할 수 있다. `budget`과 `overcharge`는 일반 재개할 수 없다. 기존 승인액이나 DB를 고쳐 우회하지 않는다.
- 통신 장애·과금 불확실·강제 종료 시 `summary.json`의 마지막 세션과 요청 상태를 제공사 청구 내역과 대조한다. 안전하게 계속할 수 있다고 확인된 경우에 한해 `python scripts/run_kvalue_v3.py resume --live --acknowledge SESSION_ID`에서 마지막 선점 세션 ID를 지정한다. 이 명령은 그 슬롯을 건너뛰고 **다음 슬롯부터 유료 요청을 시작**한다. 차단 이유를 해소하지 못하면 중단 상태를 유지한다.
- 결과는 `/var/lib/secure-autofix/kvalue-v3/v3-model-v1/summary.json`과 `summary.rows.json`에 기록한다. 실행 중 최신 상태는 DB가 보유한다. 데이터베이스와 외부 결제는 하나의 트랜잭션으로 묶을 수 없고 중단된 응답은 복구되지 않을 수 있다. 결과 미저장 시에도 자동 재전송하지 않는다.

## 남은 위험과 대시보드

공개 코드 암기, 이메일·카드 중심 7개 버그와 제한된 Hidden 입력, 입력 추정과 출력 절단, 공급자의 모델 갱신과 가격 변동이 남는다. C0는 허용한 가상 원문을 의도적으로 전송한다. 파생 탐침 0건은 탐침 범위 안에서의 관측이다. 공개·Hidden 통과만으로 일반적인 정확성을 보장할 수 없다.

다음 단계는 [결과 계약](kvalue_v3/README.md)의 `experiment_id × bug_id × condition × repetition`을 키로 쓰고 장부의 세션 ID와 시도 번호를 연결한다. 합성·검증·모델 데이터를 분리하고 커밋·이미지·설정이 다른 자료는 함께 집계하지 않는다. 진행률, 누락 슬롯, 불확실 요청과 보류액을 먼저 보여주고, 조건별 첫 시도·최종·동시 성공과 Hidden 실패율을 분자·분모와 함께 표시한다. 시간·토큰·비용·노출·복원 지표의 미측정은 그대로 둔다. 기존 7·4·6건 버그 단위 분석, 부호검정·Holm 보정과 불완전 블록의 확증 보류 규칙을 유지한다.
