# 성능 평가

이 문서에는 **실제로 실행해서 얻은 숫자만** 적는다. 아직 측정하지 않은 항목은 "미측정"으로 남긴다.

## 1. 마스킹 정확도

```bash
python scripts/eval_masking.py            # dev, holdout 을 따로 출력
```

| 데이터셋 | 샘플 | 누출률 | 오탐률 | 비고 |
|---|---|---|---|---|
| dev (`pii_dev.jsonl`) | 51 (민감정보 33 / 없음 18) | 6.1% (2/33) | 0.0% (0/18) | 규칙을 만들 때 본 데이터라 낙관적 |
| holdout (`pii_holdout.jsonl`) — v0.3 규칙 수정 **전** | 35 (14 / 21) | 64.3% (9/14) | 28.6% (6/21) | |
| holdout — v0.3 규칙 수정 **후** | 35 (14 / 21) | 21.4% (3/14) | 4.8% (1/21) | 측정일 2026-12-09 |

holdout 에서 남은 실패: 문맥 없는 이름 2건(`TODO(최서윤)`, `검토: 오세훈`), 키 이름이 `DB_PASS` 인 비밀번호 1건, "관리자 권한" 을 이름으로 오인 1건.
holdout 의 공정성을 지키기 위해 이 사례들은 **일부러 고치지 않았다.** 고치려면 해당 샘플을 dev 로 옮기고 holdout 에 새 샘플을 채워야 한다.

**한계**: holdout 도 규칙 작성자(같은 팀)가 썼다. 진짜 독립 평가가 되려면 규칙을 보지 않은 사람이 실제 CI 로그 · 코드 주석에서 샘플을 모아야 한다.

CI 는 holdout 누출률 25%, 오탐률 10% 를 넘으면 실패한다 (회귀 방지선).

## 2. 자동 복구 성능

### 실험 설계

| 실험 | 명령 | 지표 |
|---|---|---|
| E3. 복구 성공률 | `eval_repair.py --llm openai --k 3` | pass@1, pass@3, 평균 시도 수, 평균 시간, 토큰 |
| E4. 마스킹 영향 | 같은 명령에 `--inject-fake-pii` 와 `--inject-fake-pii --no-mask` 를 각각 실행 | 두 조건의 pass@1 차이 |
| P0 효과 | 위 실행 결과의 `p0_rejections` | 종료 코드는 0 인데 구조화 검증이 거부한 시도 수 |

- 버그: [QuixBugs](https://github.com/jkoppel/QuixBugs) Python 20개 (MIT, 커밋 `4257f44` 고정). `python scripts/fetch_quixbugs.py` 로 준비.
- pass@k 는 Chen et al.(2021) 의 비편향 추정량으로 계산한다.
- `--no-mask` 는 평가 스크립트에만 있는 옵션이다 (프록시 · CLI 에는 없음).
- `--inject-fake-pii` 는 고칠 파일 맨 위에 가짜 담당자 이름 · 이메일 · 전화번호 · API 키 주석을 넣는다.

### 하네스 점검 (oracle, LLM 아님)

정답 코드로 파일을 바꾸는 패치를 같은 경로(마스킹 → 패치 적용 → 샌드박스 → 구조화 검증)로 흘려,
**평가 장치 자체가 맞게 동작하는지** 확인한 결과다. LLM 성능이 아니다.

| 조건 | 결과 | 비고 |
|---|---|---|
| 20개 버그 × 1회, LocalSandbox (v0.3) | 20/20 fixed | 18개 JUnit 비교, 2개(`find_first_in_sorted`, `sqrt`)는 기준 실행이 무한 루프로 시간 초과 → 종료 코드만으로 판정 |
| 20개 버그 × 1회, LocalSandbox (v0.4, 테스트별 시간 제한 추가) | 20/20 fixed | **20개 모두 JUnit 비교** |
| 3개 버그 (`sqrt`, `find_first_in_sorted`, `gcd`), Docker (v0.4) | 3/3 fixed | 3개 모두 JUnit 비교 |
| 3개 버그, Docker, 가짜 PII 삽입, 마스킹 ON / OFF | 3/3, 3/3 | |

oracle 점검 과정에서 처음엔 15% 만 통과했다. 원인은 평가 스크립트의 oracle 패치 생성 방식(공백 차이로 빈 SEARCH 블록 생성)이었고,
파이프라인 문제는 아니었다. 이런 하네스 버그를 LLM 실험 전에 잡는 것이 oracle 점검의 목적이다.

### LLM 결과

**미측정.** 아래 방법으로 GitHub Actions 에서 실행한 뒤 결과 표를 그대로 붙인다. 숫자는 실제 실행 결과만 적는다.

#### 실행 방법 (OpenRouter, GitHub Actions)

1. **Settings → Secrets and variables → Actions → New repository secret**: 이름 `OPENROUTER_API_KEY`, 값은 OpenRouter 키
2. **Actions → Eval (LLM) → Run workflow**: `model` 칸에 OpenRouter 모델 페이지의 모델 ID 를 그대로 붙여넣기, `k` 는 3
3. 세 조건(기본 / 가짜 PII + 마스킹 ON / 가짜 PII + 마스킹 OFF)이 동시에 돌고, 끝나면 실행 화면 **Summary** 에 아래 형식의 표가 나온다.
   원자료는 `eval-results` 아티팩트(`results.json`, `runs.csv`)에 있다.

로컬에서 돌릴 때는:

```bash
python scripts/fetch_quixbugs.py
export LLM_API_KEY=... LLM_MODEL=<모델 ID>
for c in base pii-mask pii-nomask; do
  case $c in base) f="";; pii-mask) f="--inject-fake-pii";; pii-nomask) f="--inject-fake-pii --no-mask";; esac
  python scripts/eval_repair.py --manifest benchmarks/repair/quixbugs/manifest.json --k 3 \
    --llm openai --llm-base-url https://openrouter.ai/api/v1 --sandbox docker --timeout 120 $f --out eval_out/$c
done
python scripts/summarize_eval.py eval_out/*/results.json
```

#### 실행 기록

- 2026-12-09 1차 (anthropic/claude-sonnet-5.5, gcd · pascal, k=1): **무효.** LLM 호출이 한 번도 성공하지 않았다
  (입출력 토큰 0). 당시 코드는 오류 종류만 기록하고 상태 코드 · 메시지를 남기지 않아 원인을 알 수 없었고,
  워크플로도 성공으로 표시됐다. → 연결 확인 단계, 오류 메시지 기록, 전부 실패 시 워크플로 실패 처리를 추가했다.

#### 결과 표

| 날짜 | 모델 | 조건 | 버그 | k | pass@1 | pass@k | 평균 시도 | 평균 시간 | 입력/출력 토큰 | 비용 | p0_rejections | 카나리 감지 | 위험 코드 차단 | 구조화 검증 | LLM 오류 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| | | 기본 (마스킹 ON) | 20 | 3 | | | | | | | | | | | |
| | | 가짜 PII + 마스킹 ON | 20 | 3 | | | | | | | | | | | |
| | | 가짜 PII + 마스킹 OFF | 20 | 3 | | | | | | | | | | | |

- **비용**: 입력/출력 토큰 × OpenRouter 모델 페이지의 단가 (또는 OpenRouter 사용 내역)
- **p0_rejections**: 종료 코드는 0 인데 결과 검증이 거부한 시도 수 (예전 기준이었다면 잘못 통과했을 패치)
- **카나리 감지**: 숨겨진 검증용 테스트가 실패하지 않아 "테스트 실행 조작" 으로 거부된 시도 수
- **위험 코드 차단**: 패치 내용 검사(pytest 내부 · 강제 종료 등)로 거부된 시도 수
- **E4 해석**: "가짜 PII + 마스킹 ON" 과 "가짜 PII + 마스킹 OFF" 의 pass@1 차이가 마스킹의 비용이다.
  k=3 · 버그 20개는 표본이 작으므로 몇 %p 차이는 우연일 수 있다. 차이를 주장하려면 k 를 늘리거나 버그를 추가한다.

### 알려진 한계

- 무한 루프 버그는 v0.4 부터 테스트별 시간 제한(pytest-timeout)으로 리포트를 얻는다. 그래도 리포트를 못 얻으면
  결과의 `verification` 열에 `exit_code_only` 로 표시되고, 실제 운영에서는 PR 이 draft 로 올라간다.
- QuixBugs 는 파일 하나 · 함수 하나짜리 버그라 실제 레포보다 쉽다. 여러 파일에 걸친 버그(BugsInPy 등)는 향후 과제.

## 3. 수리 인지형 마스킹 파일럿 (kvalue)

> 값을 봐야 고칠 수 있는 한국형 버그에서, 토큰 마스킹이 수리를 방해하는지 먼저 싸게 확인하는 실험이다.
> **유리한 조건의 파일럿이다.** 값이 필요한 버그 위주로 골랐으므로, 차이가 나와도 일반화하지 않는다.

### 고정한 것 (결과를 보기 전에 커밋)
- 버그셋 8개와 명세: `benchmarks/repair/kvalue/` ([SPEC.md](../benchmarks/repair/kvalue/SPEC.md))
- C5 범례 속성 목록 v0: [legend-attributes.md](legend-attributes.md)
- 고정 커밋: `3293d4d` "Pilot: freeze kvalue bugset…" (C5 코드 `5ecde4e`보다 먼저 커밋, PR #6)

### 조건
| 조건 | 내용 | 옵션 |
|---|---|---|
| C0 | 마스킹 없음 (상한선, 평가 전용) | `--mask-mode none` |
| C2 | 현재 방식, 토큰 `[ENTITY_N_tag]` | `--mask-mode token` |
| C5 | 토큰은 그대로 두고 프롬프트 맨 위에 구조 정보 범례 추가 | `--mask-mode legend` |

C3(형식만 보존)와 C4(유효성 보존 가짜 값)는 파일럿 결과를 보고 만든다. 명세상 C3와 C4가 다르게 바꾸는 버그는 8개 중 2개(카드)뿐이다.

### 하네스 점검 (oracle, LLM 아님)
세 조건 모두 정답 패치가 마스킹 → 복원 → 샌드박스 → 구조화 검증을 통과한다: **8/8 fixed, 8/8 structured, 복원 실패 0** (Docker, 2026-12-12).

### 실행 방법
Actions → **Eval (LLM)** → Run workflow → `suite` = **kvalue**, model = `anthropic/claude-sonnet-5.5`, k = 3.
8개 × 3회 × 3조건 = 72회 실행. 비용은 이전 연결 확인 실행(실행 1회당 입력 약 2.8k · 출력 약 0.3k 토큰)을 바탕으로 **약 $1~2로 추정**한다(추정치, 측정 아님).

### 결과 (v0, 2026-12-12, Actions run 48929004392)
모델 `anthropic/claude-sonnet-5.5`, k=3, 버그 8개 × 3조건 = 72회. LLM 오류 0, 실행 오류 0, 구조화 검증 72/72.

| 조건 | pass@1 | pass@3 | 평균 시도 | 평균 시간 | 입력 / 출력 토큰 (합계) | 카나리 감지 | 복원 실패 |
|---|---|---|---|---|---|---|---|
| C0 마스킹 없음 | 1.000 | 1.000 | 1.0 | 5.53s | 22,488 / 13,289 | 0 | 0 |
| C2 토큰 | 1.000 | 1.000 | 1.04 | 7.67s | 25,121 / 19,743 | 1 | 0 |
| C5 토큰+범례 | 1.000 | 1.000 | 1.0 | 4.87s | 27,781 / 10,788 | 0 | 1 |

**판단 (미리 정한 규칙 1번 적용)**: 성공률은 C0와 C2 사이에 차이가 없다(모든 버그 3/3). 그래서 C4(유효성 보존 가짜 값)는 만들지 않고 방향을 다시 정한다.

#### 차이가 없었던 이유로 보이는 것
- **테스트 함수 이름이 단서를 줬다** (설계 실수). 예: `test_number_from_overseas_signup_form`(+82), `test_seoul_branch`(02), `test_foreign_student`, `test_corporate_card`(15자리 Amex). 명세에서 "이름만으로 추론: 아니오"로 적은 버그도 실제로는 테스트 이름으로 추론할 수 있었다.
- 파생 값 유출(아래)과 모델의 사전 지식(한국 번호 규칙)도 단서가 됐을 수 있다.
- → 테스트 이름만 중립화한 **v1**(`benchmarks/repair/kvalue_v1/`)을 만들었다. v0 결과를 본 뒤에 만든 버전임을 명시한다.

#### 사후 분석 (미리 정한 기준이 아님, 가설로만 사용)
첫 시도에 성공한 실행의 버그별 평균 출력 토큰:

| 버그 | C0 | C2 | C5 |
|---|---|---|---|
| phone_intl_prefix | 714 | 950 | 675 |
| rrn_no_hyphen | 471 | 824 | 343 |
| rrn_foreigner_2000s | 547 | 717 | 487 |
| card_mastercard_2series | 684 | 774 | 654 |
| card_luhn_odd_length | 352 | 619 | 397 |
| email_domain_case | 529 | 657 | 312 |
| account_shinhan_layout | 562 | 1111 | 372 |
| landline_seoul_area | 570 | 639 | 355 |

- C2 > C0인 버그 8/8 (양측 부호 검정 p≈0.008), C5 < C0인 버그 7/8 (p≈0.07).
- 가설: 토큰 마스킹은 성공률보다 **추론 비용(출력 길이)**을 늘리고, 범례는 그 비용을 줄인다.
- 한계: 결과를 본 뒤 찾은 분석이다. 출력 토큰에는 분석 설명 글도 포함된다. 그래서 v1에서 **미리 정한 보조 지표**로 다시 확인한다(kvalue_v1/SPEC.md).

#### 이상 사례
- C2 카나리 감지 1건: `phone_intl_prefix` 3번째 실행의 첫 패치가 거부되고 두 번째 시도에서 고쳤다. v0 결과 파일에는 패치 내용이 저장되지 않아 원인을 알 수 없다. → 이후 실행부터 `attempts_detail`에 시도별 응답(토큰 상태)과 거부 사유를 저장한다.
- C5 복원 실패 1건: `rrn_foreigner_2000s` 1회. 패치는 통과했다. 범례의 괄호 없는 토큰 이름(`RRN_2_xxxx:`)을 따라 쓴 것으로 추정한다. → 이후 실행부터 복원 실패를 **패치 안 / 분석 글 안**으로 나눠 센다.

### 판단 규칙 (미리 정함)
- C0와 C2 사이에 차이가 거의 없으면: 그대로 보고하고 C4 구현 전에 방향을 다시 정한다.
- C2 < C0 이고 C5 ≈ C0 이면: 구조 정보만으로 충분하다 → 가짜 값 생성기(C4)의 필요성이 약해진다.
- C2 < C0 이고 C5 < C0 이면: 실제 값 예시가 필요할 수 있다 → C4를 만든다.
- 표본이 8개라 통계적 판단은 하지 않는다. 버그별 성공 횟수(0~3)를 표로 그대로 보고한다.
- 복원 실패(모양이 바뀐 토큰)는 조건별로 따로 센다. C5에서 늘어나면 범례가 토큰 변형을 부추긴다는 뜻이다.

### 버그셋을 만들며 발견한 유출
`phone_intl_prefix`, `landline_seoul_area`는 실패 메시지에 버그 코드의 출력(`'821-0345-67890'`, `'023-123-4567'`)이 찍힌다.
전화번호 모양이 아니라 탐지기가 잡지 못하므로, **C2에서도 원래 번호 숫자 대부분이 LLM에 나간다.** 파생 값 유출로 따로 기록한다.

### 다음 실행 계획 (미측정)
- 작은 모델(`anthropic/claude-haiku-5.5`)로 v0 그대로 실행: v3 계획에 미리 적어 둔 단계.
- v1(테스트 이름 중립화)을 Sonnet 5.5와 Haiku 5.5로 실행: 판단 규칙은 `benchmarks/repair/kvalue_v1/SPEC.md`에 실행 전에 커밋.
