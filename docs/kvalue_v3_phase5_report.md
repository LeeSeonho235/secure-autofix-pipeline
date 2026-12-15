# kvalue_v3 5단계 · 응답 판정과 본실험 준비

2026-12-16 KST | [개발 브랜치](https://github.com/LeeSeonho235/secure-autofix-pipeline/tree/feat/kvalue-v3-external-benchmark) | 기준 [8a80d64](https://github.com/LeeSeonho235/secure-autofix-pipeline/commit/8a80d64e2abc300ade6eef238c79b7f9ce2957da)

**무과금 검증은 통과했다. 실제 API 요청 0회, 지출 0달러, 보류액 0달러다.** 개인 PC의 영속 Linux 환경 설치와 별도의 지출 승인 두 건은 남아 있다. 실제 계정의 제공사 접근, 지연, 토큰 사용량, 비용 응답, 수리 성능은 미측정이다.

- [종료 사유 판정 추가 사전등록](https://github.com/LeeSeonho235/secure-autofix-pipeline/commit/43dd3b7f1b0a6a391c293c699a20fb3b11895f07) 후 코드 변경을 게시했다. [등록 원문](prereg/2026-12-16-kvalue-v3-finish.md)은 실제 모델 관측 전에 확정했다.
- 최종 실행 코드 커밋 SHA는 [`0fec7983668fb57fdb25151e78e0e5924c83fc2c`](https://github.com/LeeSeonho235/secure-autofix-pipeline/commit/0fec7983668fb57fdb25151e78e0e5924c83fc2c)다. [Actions 검증](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49607518825)과 향후 호스트 설치는 이 SHA를 기준으로 한다. [후속 보고서 커밋 이력](https://github.com/LeeSeonho235/secure-autofix-pipeline/commits/feat/kvalue-v3-external-benchmark/docs/kvalue_v3_phase5_report.md)에서 문서·증거를 구별한다. 체크아웃에서는 `git log -1 --format=%H -- docs/kvalue_v3_phase5_report.md`로 보고서의 커밋을 확인할 수 있다.
- 1~4단계의 원자료와 [4단계 검증 결과](kvalue_v3_phase4_report.md)를 사용했다. 데이터셋, oracle, Hidden Test, 마스킹, 샌드박스 보호 설정과 기존 사전등록 문서는 변경하지 않았다.

## 1. 문제 재현과 판정 변경

수정 전 `8a80d64`의 `Router._read()`에 고정 모델·제공사, 단일 choice, 모의 비용 0.00012달러를 넣고 종료 사유를 바꿨다. 네트워크는 쓰지 않았다. 본문이 있으면 아래 비정상 종료 7종 모두 `(None, text)`를 반환했다. 이는 수리기로 전달될 수 있다는 뜻이다. 실제로 잘못된 패치가 적용됐다는 관측은 없다.

[OpenRouter 응답 규격](https://openrouter.ai/docs/api_reference/overview)과 [오류·출력 제한 안내](https://openrouter.ai/docs/api_reference/errors-and-debugging)에 따라 정규화한 `finish_reason`으로 판정한다. `native_finish_reason`이나 본문 내용으로 누락된 값을 보충하지 않는다. 아래 표는 다른 이상이 없고 비용이 확인된 경우다.

| 단일 choice의 상태 | 수정 전 수신 판정 | 수정 후 처리 | 연구 판정 |
|---|---|---|---|
| `stop`과 정상 본문 | 수락 | 일반 텍스트만 수리기로 전달 | 공개 검사 후 통과한 패치만 Hidden 검사 |
| `length` | 수락 | 본문 전량 폐기, 슬롯 종료 | 출력 제한 `failed`, 성공 0 |
| `error` | 수락 | `provider_error` | `infra_error`, 전체 일시 정지 |
| `content_filter` | 수락 | 제공사 차단, 슬롯 종료 | `blocked`, 성공 0 |
| `tool_calls` | 수락 | 요청하지 않은 도구 사용 | `infra_error`, 전체 일시 정지 |
| JSON null | 수락 | `finish_null` | `infra_error`, 전체 일시 정지 |
| 키 누락 | 수락 | `finish_missing` | `infra_error`, 전체 일시 정지 |
| 알 수 없는 값 | 수락 | `finish_unknown`, 원문 폐기 | `infra_error`, 전체 일시 정지 |
| `stop`과 공백·빈 본문 | `empty` | `empty` 유지 | `infra_error`, 전체 일시 정지 |
| `stop`과 잘못된 패치 | 수락 | 정상 수신 후 형식·공개 검사에서 오답 처리 | 시도 1회 소모, 슬롯당 최대 3회 |

[수신기](../scripts/kvalue_v3/openrouter.py)는 HTTP 오류, 오류 객체, 모델·제공사 불일치, 단일 choice 위반, 도구·거절 정보와 모순되는 정상 종료도 거부한다. 잘린 답을 제외하면 긴 출력을 요구하는 조건의 성능이 과대평가될 수 있다. 출력 제한과 정책 차단 모두 첫 시도·최종 성공률의 가용 분모와 계획 분모에 남긴다. 패치 적용·재전송 없이 다음 독립 슬롯으로 이동한다. 전송 전 게이트웨이 차단과 달리 API 시도 1회, 정상 수신 0회다.

**과금은 별도로 판정한다.** [사용량 문서](https://openrouter.ai/docs/cookbook/administration/usage-accounting)와 [장부 구현](../scripts/kvalue_v3/ledger.py)에 따라 응답 실패·HTTP 오류에도 유효한 유한 비음수 JSON 숫자 `usage.cost`가 있으면 0을 포함해 지출로 보존하고 보류를 해제한다. 장애로 인한 일시 정지는 그대로 유지한다. 선점액 초과도 실제 보고액을 기록하고 추가 전송을 차단한다. 금액이 없거나 무효이면 미측정으로 유지하고 전액을 보류하며 전체를 정지한다. 이때도 출력 제한·정책 차단의 관측은 유지한다. 정상 텍스트에 비용만 없으면 정상 수신과 과금 불확실을 모두 1회로 세고 수리 전에 정지한다.

## 2. 한 번만 보내는 독립 호환성 검사

[독립 실행기](../scripts/check_kvalue_v3_provider.py)는 본실험 계획·DB·버그·테스트를 읽지 않는다. 본실험과 같은 [라우터 설정](../scripts/kvalue_v3/openrouter.py)을 사용한다. 고정 문장 `Reply with the word ready.` 하나만 보낸다. 응답의 문구 자체는 채점하지 않는다.

| 구분 | 호환성 검사 | 본실험 |
|---|---|---|
| ID | `v3-provider-v1` | `v3-model-v1` |
| 전용 디렉터리 | `/var/lib/secure-autofix/kvalue-v3-provider` | `/var/lib/secure-autofix/kvalue-v3` |
| 장부 | ID 하위의 선점·정산·결과 JSON | ID 하위의 SQLite, 잠금, SHA-256 파일 |
| HTTP 상한 | 전체 1회, 자동 재시도·리디렉션 금지 | 슬롯당 최대 3회, 전체 최대 252회 |
| 최초 승인 | 별도 금액, 키 한도와 확인 표시 필요 | 별도 금액, 계획·설정·커밋·이미지 고정 |

- 무인자 또는 `--dry-run`은 미승인 템플릿만 출력한다. `--simulate`는 임시 장부와 `httpx.MockTransport`만 사용한다. 유료 검사는 영속 Linux의 깨끗한 체크아웃과 대화형 터미널에서 한 번만 허용한다. CI·GitHub Actions와 임의의 `LLM_EXTRA_BODY`는 거부한다.
- 전송 전 전용 디렉터리를 배타적으로 만들고 승인을 이동한 뒤 선점 기록을 동기화한다. 정산을 결과보다 먼저 저장한다. 키·본문·임의의 오류 문자열을 저장하지 않는다. 중단, 결과 쓰기 실패, 응답 유실 시에는 재전송 기능이 없다. 디렉터리 삭제나 승인 복사로 우회하지 않는다.
- `compatible=true`에는 모델·제공사 일치, 정상 `stop`, 비어 있지 않은 본문, 한도 내 비용, 입력·출력 토큰이 필요하다. 추론 토큰은 제공된 경우 검증한다. `response_seconds`는 선점 후 응답을 판독할 때까지의 시간이다. `status=completed`는 기록 완료만 뜻한다.
- `new --live --limit 1`은 본실험의 첫 슬롯을 소모하고 최대 3회 과금될 수 있어 연결 검사에 쓰지 않는다.

## 3. 경로와 비용 재검증

2026-12-16 KST에 [모델 가격과 제공사 목록](https://openrouter.ai/anthropic/claude-haiku-5.5), [Claude Platform on AWS 카탈로그](https://openrouter.ai/provider/claude-on-aws), [제공사 선택 규격](https://openrouter.ai/docs/guides/routing/provider-selection)을 확인했다. 모델과 해당 제공사가 공개 목록에 있다. 계정별 접근 권한, 실제 가용 용량 및 이 경로의 응답 형식은 승인 후에만 확인할 수 있다.

- 모델 `anthropic/claude-haiku-5.5`, 제공사 `claude-on-aws` 하나만 `only`와 `order`에 지정한다. `allow_fallbacks=false`, 실제 응답 제공사 `Claude Platform on AWS`와 모델 ID의 일치를 요구한다. temperature 0.1, 시간 제한 120초, 입력 한도 32,768, 출력 상한 8,192로 두 실행기가 같다.
- 100만 토큰당 입력 0.10달러, 출력 0.50달러, 별도 요청 요금 상한 0달러다. 요청 직전 **(32,768 × 0.10 + 8,192 × 0.50) / 1,000,000 = 0.0073728달러**를 선점한다. 입력 검사는 메시지 JSON의 UTF-8 바이트 수에 여유 1,024를 더한다. 실제 제공사 토큰화나 최종 청구액을 보장하지 않는다.
- 설명용으로 본실험 1회에 입력 2,000·출력 1,000토큰, 호환성 검사 1회에 모의 입력 12·출력 2토큰을 가정했다. 추론 토큰은 출력에 포함되므로 더하지 않는다.

| 범위 | 가정에 따른 추정 USD | 한도 기준 최대 추정 USD |
|---|---:|---:|
| 별도 호환성 검사 1회 | 0.0000022 | 0.0073728 |
| 본실험 84회, 슬롯당 1회 | 0.0588 | 0.6193152 |
| 본실험 최대 252회 | 0.1764 | 1.8579456 |

**본실험에 2달러를 검토하면 최대 추정액 대비 0.1420544달러의 여유가 있다. 지출 승인은 아직 없다.** 호환성 검사 예산은 별도다. 최초 승인액을 장부에 고정하고, 잔액이 다음 선점액보다 작으면 전송하지 않는다. 승인 후 파일을 편집해도 같은 장부의 한도가 늘지 않는다.

실행 후 토큰 기반 추정치는 실제 입력·출력에 위 단가를 곱한다. 사용량이 빠지면 추정치는 null이다. 확인 지출은 응답별 `usage.cost`로만 계산한다. 장부는 요청마다 10⁻⁹달러 단위로 올림한다. `remaining_nusd = budget_nusd - spent_nusd - held_nusd`다. 불확실한 요청 하나당 최대 7,372,800 nUSD가 보류된다. 모든 금액을 대조할 수 있을 때만 `research.reported_cost_usd`에 보고액 합계가 나온다.

## 4. 검증 결과와 보존한 증거

| 검증 | 결과 |
|---|---|
| Windows, 저장소 Python 3.12.14 | 관련 테스트 174개 통과, POSIX 소유권·권한 1개 제외. Ruff 통과 |
| [Ubuntu 24.04 Job](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49607518825/job/152767452818) | CPython 3.12.14, 해시 고정 의존성, 관련 테스트 122개 통과. Linux 전용 검사 포함 |
| [독립 검사 모의 실행](../tests/test_v3_provider.py) | `synthetic=true`, 요청 1회, 모델·제공사 일치, `stop`, 토큰 12/2/0, 가상 비용 2,200 nUSD, 보류 0 |
| [호스트 점검](../scripts/check_kvalue_v3_host.py) | ext4, Docker 비루트·읽기 전용 루트·권한 상승 금지·유효 capability 0·루프백만 확인. 합성 SQLite 동시 쓰기 차단, 닫은 뒤 다시 열기와 수동 일시 정지 후 재개 성공. 모델 요청 0회 |
| 미승인 템플릿 | `dry-run --docker`와 독립 `--dry-run`의 커밋·설정 일치, 서로 다른 ID, 두 승인액 모두 null. 검사 키 한도·확인도 null |

[실행 49607518825](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49607518825)에서 `phase5`만 성공했고 기존 전체 검증과 러너 간 합성 인계 작업은 건너뛰었다. 브랜치와 체크아웃 SHA를 대조했다. 기존 `eval.yml`을 실행하지 않았으며 CI에는 실제 모델 키를 연결하지 않았다. [전용 워크플로](../.github/workflows/kvalue-v3.yml)는 이 브랜치의 관련 경로 push만 자동 검증하며, 이력에 남은 전체 검증은 수동 선택으로 분리했다.

- [라우터 회귀 검사](../tests/test_v3_router.py)는 유효한 패치 형태의 본문조차 비정상 종료 시 채점에 도달하지 않음을 검증했다. 모의 timeout·429·500과 비용 있는 실패, 빈 본문, 미지의 값, 누락, 모델·제공사 불일치, 도구 호출, 사용량·비용 누락, 과다 청구를 확인했다.
- 독립 검사에서 선점 후 강제 중단, 정산 후 결과 쓰기 실패, 중복 실행, 민감 본문 미저장, 승인 한도·키 한도, CI 차단을 확인했다. [본실험 검사](../tests/test_v3_live.py)에서 출력 제한·정책 차단 뒤 동일 슬롯을 재요청하지 않고 다음 슬롯으로 이동함을 확인했다.
- [다운로드 검증 기록](prereg/results/2026-12-16-kvalue-v3-phase5/run.json)에 이미지 ID와 해시를 보존했다. [ZIP 16912031536](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49607518825/artifacts/16912031536)은 2270바이트이고 SHA-256은 `01be9e6a61078beb225b1facbc203ad5c0ee5da78f7c73fb069e41c537bc5e35`다. 다운로드 사본과 GitHub digest 및 내부 JSON 4개의 해시와 Job 로그를 대조했다. CI 산출물 보존 기간은 14일이다. 이 기록은 실제 호스트의 승인이나 유료 체크포인트로 사용할 수 없다.
- 이전 84개 합성 계획과 대표 수리 3건의 결과는 [4단계 증거](prereg/results/2026-12-16-kvalue-v3-phase4/recheck/run.json)를 유지했다. 이번 단계의 Docker 검증 범위는 격리와 실행 준비다. Windows와 Ubuntu 테스트에는 중복 항목이 있으므로 통과 수를 합산하지 않는다.

## 5. 개인 PC와 영속 Linux 준비

읽기 전용으로 조사했다. 설정 변경, 설치, 배포판 생성, 재부팅은 수행하지 않았다.

| 항목 | 확인 결과 |
|---|---|
| Windows | Windows 10 Pro 22H2 x64, 빌드 19045.6466. 현재 세션 비관리자 |
| 가상화 | Ryzen 5 3600, 12 논리 프로세서, RAM 16 GiB. 펌웨어 가상화·VM 모니터 확장·SLAT 지원, 현재 하이퍼바이저 미실행 |
| WSL2 | OS·하드웨어 지원. 기본 `wsl.exe`만 확인. WSL 및 Virtual Machine Platform 기능 꺼짐, 별도 WSL 패키지·등록 배포판·Ubuntu 없음 |
| Docker | Desktop, Engine, CLI, 서비스 설치 흔적 없음 |
| Python | Windows 기본 3.12.10, 저장소 가상 환경 3.12.14. Linux용 환경 미구성 |
| 저장소 | C 드라이브 약 14.6 GiB, D 드라이브 약 111.0 GiB 여유. 모두 NTFS. 본 PC의 Linux 파일시스템과 재부팅 후 체크포인트 보존 미검증 |

### 사용자 설치 승인이 필요한 부분

1. 여유 공간을 고려해 OneDrive 외부의 `D:\WSL\Ubuntu-24.04`에 WSL2 가상 디스크를 두는 방식을 권장한다. Linux 안에서 `~/work`와 `/var/lib`를 사용한다. `/mnt/c`, `/mnt/d`, OneDrive 경로에 활성 SQLite를 두지 않는다. [Microsoft의 파일시스템 안내](https://learn.microsoft.com/en-us/windows/wsl/filesystems)를 따른다.
2. WSL2 가상 머신을 실행하려면 Windows 선택 기능 활성화와 재부팅이 필요하다. 사용자가 승인한 후 [Microsoft 설치 안내](https://learn.microsoft.com/en-us/windows/wsl/install)에 따라 **관리자 PowerShell**에서 아래 명령을 실행하고 Windows를 재부팅한다. 현재 기본 실행 파일이 옵션을 지원하지 않으면 [수동 설치 안내](https://learn.microsoft.com/en-us/windows/wsl/install-manual)의 WSL·가상 머신 플랫폼 활성화와 커널 업데이트 절차를 따른다.

```powershell
wsl.exe --install --no-distribution
```

3. 재부팅 후 사용할 Windows 계정에서 WSL 업데이트와 배포판 설치를 진행한다. [WSL 명령 안내](https://learn.microsoft.com/en-us/windows/wsl/basic-commands)와 로컬 도움말에서 `--location` 지원 및 배포판 이름을 먼저 확인한다. 지원하지 않으면 디스크 위치를 정할 수 있는 최신 WSL을 준비한 후 진행한다.

```powershell
wsl.exe --update
wsl.exe --set-default-version 2
wsl.exe --list --online
wsl.exe --help
wsl.exe --install -d Ubuntu-24.04 --location D:\WSL\Ubuntu-24.04
wsl.exe --list --verbose
```

4. Ubuntu의 VERSION이 2인지 확인하고 Linux 일반 사용자 계정을 만든다. Ubuntu에 Git, CPython 3.12.14와 venv, util-linux, [Docker Engine](https://docs.docker.com/engine/install/ubuntu/)을 준비한다. 필요시 [WSL systemd 설정](https://learn.microsoft.com/en-us/windows/wsl/systemd)을 검토한다. Docker 데몬 실행과 일반 사용자의 `docker info` 성공을 확인한다. [docker 그룹은 루트 수준 권한을 부여](https://docs.docker.com/engine/install/linux-postinstall/)하므로 권한 부여에도 별도 판단이 필요하다. 실험 자체는 일반 사용자로 실행한다.

### 설치 후 Ubuntu에서 수행할 무과금 절차

깨끗한 새 Linux 작업공간에서 아래 순서로 진행한다. 명령 중 하나라도 실패하면 유료 단계로 진행하지 않는다. 호스트에서 빌드한 이미지 ID는 CI와 달라질 수 있다. 호스트의 실제 ID를 승인 시점부터 고정한다.

```bash
set -e
umask 077
mkdir -p ~/work
cd ~/work
git clone --single-branch --branch feat/kvalue-v3-external-benchmark https://github.com/LeeSeonho235/secure-autofix-pipeline.git
cd secure-autofix-pipeline
git checkout --detach 0fec7983668fb57fdb25151e78e0e5924c83fc2c
test "$(git rev-parse HEAD)" = "0fec7983668fb57fdb25151e78e0e5924c83fc2c"
test -z "$(git status --porcelain)"
test "$(python3.12 --version)" = "Python 3.12.14"
python3.12 -m venv .venv
. .venv/bin/activate
export PYTHONPATH=src
python -m pip install --require-hashes --only-binary=:all: -r docker/v3-host.lock
python -m pip check
docker info >/dev/null
docker build --platform linux/amd64 -f docker/v3.Dockerfile -t secure-autofix-sandbox:py312 docker
mkdir -p eval_out/phase5
python scripts/check_kvalue_v3_host.py > eval_out/phase5/host.json
python scripts/check_kvalue_v3_provider.py --dry-run > eval_out/phase5/provider-template.json
python scripts/check_kvalue_v3_provider.py --simulate > eval_out/phase5/mock.json
python scripts/run_kvalue_v3.py dry-run --docker > eval_out/phase5/study-template.json
python scripts/run_kvalue_v3.py new --simulate --limit 1 --state eval_out/phase5/persistence.sqlite --out eval_out/phase5/persistence.json
```

마지막 한 슬롯은 호스트 지속성 확인용 **합성** 실행이다. 기존 파일이 있으면 삭제하거나 신규 생성하지 않는다. Windows 재부팅 후 같은 Ubuntu 사용자로 다음을 확인한다.

```bash
cd ~/work/secure-autofix-pipeline
. .venv/bin/activate
export PYTHONPATH=src
docker image inspect --format '{{.Id}}' secure-autofix-sandbox:py312
python scripts/run_kvalue_v3.py status --simulate --state eval_out/phase5/persistence.sqlite --out eval_out/phase5/persistence.json
python scripts/run_kvalue_v3.py resume --simulate --limit 1 --state eval_out/phase5/persistence.sqlite --out eval_out/phase5/persistence.json
```

이미지 ID와 `host.json`을 대조한다. 첫 상태에서 기존 1개와 수동 정지, 재개 시 `reused=1`, `executed=1`, 유실·미확정 0을 확인한다. CI 임시 호스트의 닫기·재개 성공만으로 이 절차를 생략할 수 없다.

## 6. 승인 후에만 실행하는 명령

**여기서부터는 이번 단계에서 실행하지 않았다.** 독립 검사의 성공으로 본실험 지출까지 승인되지는 않는다. 사용자는 두 목적별로 승인 금액과 키 한도를 따로 결정한다.

### 공통 사전 확인

- 승인 당일 공개 가격과 경로를 다시 확인한다. 단가·모델·제공사·종료 규격이 바뀌면 먼저 추가 등록하고 재검증한다. 각 용도별로 새 전용 키를 사용하고 [OpenRouter 지출 한도](https://learn.openrouter.ai/courses/guardrails/cap-spend)와 남은 금액을 확인한다. 한도는 승인액 이내로 두고 자동 초기화, 키 공유, BYOK, 추가 요금 기능은 사용하지 않는다. 키 관리 API를 호출하지 않으므로 프로그램은 실제 키 한도와 입력한 키의 연결을 독립 검증할 수 없다.
- Linux 관리자는 위 표의 두 디렉터리를 각각 실행자 소유, 권한 0700, 영속 로컬 파일시스템에 준비한다. 심볼릭 링크나 복제한 장부를 쓰지 않는다. 기존 실험·승인 파일이 있는지 먼저 확인한다. `approval.json`은 승인자가 해당 호스트의 미승인 템플릿을 검토한 뒤 소유자 전용 일반 파일로 한 번만 제공한다. 권한은 0600으로 두고 금액은 소수점 이하 최대 9자리인 양수 십진 **문자열**로 쓴다.
- Ubuntu 작업공간에서 가상 환경을 활성화하고 `export PYTHONPATH=src`를 적용한다. Git 상태는 깨끗해야 한다. 조직의 송신 허용 정책, `EGRESS_MODE=allowlist`, 임의의 추가 옵션 없음, CI 밖의 대화형 터미널을 확인한다. 키는 프롬프트에서 숨김 입력한다. 문서·환경 파일·명령 인자·GitHub Secrets에 넣지 않는다.

### A. 독립 검사 승인 후

호스트의 `provider-template.json`에서 `approved_usd`, `key_limit_usd`와 `key_limit_confirmed`만 바꾼다. 사용자가 키 상한을 확인한 경우에만 마지막 값을 불리언 true로 둔다. `0.0073728 ≤ key_limit_usd ≤ approved_usd`를 만족해야 한다. 위치는 `/var/lib/secure-autofix/kvalue-v3-provider/approval.json`이다.

```bash
python scripts/check_kvalue_v3_provider.py --live
```

이후 읽기 전용 점검은 `python scripts/check_kvalue_v3_provider.py --status`로 한다. `compatible=true`, 요청 1회, 정상 모델·제공사·종료 사유, 토큰과 비용, 보류 0을 확인하고 키 사용 내역과 대조한다. 실패·중단·미확정이면 같은 명령을 반복하지 않는다. 상태를 보존하고 사람이 청구와 원인을 검토할 때까지 본실험을 보류한다.

### B. 검사 결과 확인과 본실험 별도 승인 후

호스트의 `study-template.json`에서 `approved_usd`만 바꾼다. 위치는 `/var/lib/secure-autofix/kvalue-v3/approval.json`이다. 본실험 전용 키에 별도의 한도를 설정한다. 아래 명령은 **남은 예산 범위에서 전체 본실험을 시작**하므로 신규 시작에 한 번만 사용한다.

```bash
python scripts/run_kvalue_v3.py new --live
```

| 상황 | 명령과 효과 |
|---|---|
| 상태 확인 | `python scripts/run_kvalue_v3.py status --live`로 전송 없이 현재 장부와 요약을 확인한다. |
| 정상 일시 정지 후 계속 | `python scripts/run_kvalue_v3.py resume --live`로 같은 장부의 미시작 슬롯부터 유료 요청을 계속한다. |
| 장애·강제 종료 후 검토 | 마지막 선점 ID와 청구 내역을 대조한다. 계속할 근거와 승인이 있을 때만 `python scripts/run_kvalue_v3.py resume --live --acknowledge SESSION_ID`의 ID를 실제 값으로 바꾼다. 해당 슬롯은 건너뛰고 다음 슬롯부터 과금될 수 있다. 미확정액을 환급하거나 유실을 복구하지 않는다. |

본실험 결과는 `/var/lib/secure-autofix/kvalue-v3/v3-model-v1/summary.json`과 `summary.rows.json`에 저장된다. 한 호스트와 최초 승인액, `state.sqlite`, `.lock`, `.sha256`, 소비한 승인 원본을 함께 보존한다. 파일 유실·해시 불일치·예산 부족·과다 청구 시 멈춘다. DB 신규 생성, 오래된 백업·CI artifact로의 롤백, 동일 승인 재사용은 중복 과금 위험이 있다. 외부 요청과 로컬 정산 사이의 강제 종료는 원자적으로 처리할 수 없다.

## 7. 연구 완료를 판단하는 기준

- 외부 자연 버그 7개, C0 원문·C2 마스킹 토큰·C2v 변수형 토큰·C6 모양과 길이 범례, 3반복, 84슬롯을 유지한다. 반복마다 시작 조건을 한 칸 순환한다. 슬롯당 최대 3회, 공개 23개와 Hidden 35개를 별도 채점한다. Hidden 결과는 수리 피드백으로 전달하지 않는다. 대역 검사는 비활성으로 유지한다. 기존 승인 가상 자료만 사용하고 독립 표본 수는 버그 7개다.
- `missing=0`은 모든 슬롯을 선점했다는 뜻이다. [연구 완료 검사](../scripts/kvalue_v3/completion.py)의 `research.complete`와 `research.reasons`를 함께 읽는다. 실모델과 제공사 검증, 84개 결과, `groups.all.complete`에 대응하는 `research.stats_complete`, `finishes_verified`가 필요하다. 일시 정지나 `lost_sessions`가 있거나 `infra_errors`, `hidden_infra_errors`, `ungraded_public_passes` 중 하나라도 0이 아니면 미완료다.
- `uncertain_requests`, `unpriced_requests`, `held_nusd`는 0이어야 한다. 각 시도와 장부의 세션·비용, `spent_nusd`, `remaining_nusd`를 대조해 `ledger_balanced`를 확인한다. [회귀 테스트](../tests/test_v3_completion.py)는 합성·미판정·유실·비용 불일치 등의 거짓 완료를 차단한다. 이전 자료는 계속 분석할 수 있지만 종료 사유를 입증하지 못한 자료로 이번 기준의 완료를 선언할 수 없다.

현재 남은 순서는 **개인 PC 설치와 영속성 검증 → 독립 검사 별도 승인과 실응답 확인 → 본실험 별도 승인**이다. 연구 결과는 아직 없다.
