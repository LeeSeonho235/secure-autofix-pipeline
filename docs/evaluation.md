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
| 20개 버그 × 1회, LocalSandbox | 20/20 fixed | 18개 JUnit 비교, 2개(`find_first_in_sorted`, `sqrt`)는 기준 실행이 무한 루프로 시간 초과 → 리포트 없음 → 종료 코드만으로 판정 |
| 3개 버그, Docker, 가짜 PII 삽입, 마스킹 ON / OFF | 3/3, 3/3 | |

oracle 점검 과정에서 처음엔 15% 만 통과했다. 원인은 평가 스크립트의 oracle 패치 생성 방식(공백 차이로 빈 SEARCH 블록 생성)이었고,
파이프라인 문제는 아니었다. 이런 하네스 버그를 LLM 실험 전에 잡는 것이 oracle 점검의 목적이다.

### LLM 결과

**미측정.** 이 작업 환경에는 LLM API 키가 없어서 실행하지 못했다. 측정 후 아래 표를 채운다.

| 날짜 | 모델 | 조건 | 버그 | k | pass@1 | pass@3 | 평균 시도 | 평균 시간 | 입력/출력 토큰 | 비용 | p0_rejections |
|---|---|---|---|---|---|---|---|---|---|---|---|
| | | 마스킹 ON | 20 | 3 | | | | | | | |
| | | 가짜 PII + 마스킹 ON | 20 | 3 | | | | | | | |
| | | 가짜 PII + 마스킹 OFF | 20 | 3 | | | | | | | |

```bash
python scripts/fetch_quixbugs.py
export LLM_API_KEY=... LLM_MODEL=gpt-4o-mini
for cond in "" "--inject-fake-pii" "--inject-fake-pii --no-mask"; do
  python scripts/eval_repair.py --manifest benchmarks/repair/quixbugs/manifest.json \
    --k 3 --llm openai --sandbox docker --timeout 60 $cond --out "eval_out/$(echo $cond | tr -d ' -')"
done
```

비용은 `results.json` 의 `total_in_tokens` · `total_out_tokens` 에 모델 단가를 곱해 계산한다.

### 알려진 한계

- 버그 버전이 무한 루프인 문제는 기준 실행이 시간 초과되어 JUnit 리포트가 없고, 종료 코드만으로 판정된다
  (결과의 `verification` 열에 `exit_code_only` 로 표시). pytest-timeout 을 샌드박스 이미지에 넣으면 개선할 수 있다.
- QuixBugs 는 파일 하나 · 함수 하나짜리 버그라 실제 레포보다 쉽다. 여러 파일에 걸친 버그(BugsInPy 등)는 향후 과제.
