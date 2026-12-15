# 🔐 Secure AutoFix Pipeline

**LLM 보안 프록시 기반 PII 자동 마스킹 및 Docker 샌드박스 자율 코드 복구 CI/CD 시스템**

개발자가 AI를 쓸 때 민감정보가 외부로 새지 않게 막고, AI가 고친 코드를 격리된 환경에서 검증한 뒤 PR로 올려주는 시스템입니다.

```
CI 실패 → 로그·코드 수집 → 🔒 PII 마스킹 → LLM 패치 생성 → 🔓 복원 → 🐳 Docker 테스트 → ✅ 자동 PR → 👀 사람 리뷰·머지
                                                                       └─ 실패 시 로그 피드백 후 재시도 (횟수 제한)
```

---

## 왜 필요한가

| | 기존 코드 복구 도구 | 기존 PII 마스킹 도구 | **이 프로젝트** |
|---|:---:|:---:|:---:|
| 외부 LLM 전송 전 민감정보 마스킹 | ❌ | ✅ | ✅ |
| 실패 원인 분석 + 패치 생성 | ✅ | ❌ | ✅ |
| 격리 환경에서 패치 검증 | △ | ❌ | ✅ |
| 검증된 패치만 PR (human-in-the-loop) | △ | ❌ | ✅ |

보안(마스킹)과 자동화(수정·검증·PR)를 **하나의 파이프라인**으로 묶은 것이 핵심 차별점입니다.

---

## 아키텍처

```mermaid
flowchart LR
    CI[CI 실패<br/>GitHub Actions] --> COL[Collector<br/>로그·관련 파일 수집]
    COL --> GW

    subgraph GW[🔒 Secure Gateway / Proxy]
        direction TB
        DET[탐지기<br/>Regex · Key-Value · 한국어 이름 · NER] --> MASK[마스킹<br/>홍길동 → NAME_1]
        MASK --> LEAK{누출 검사<br/>원본 값 잔존?}
        RESTORE[복원<br/>NAME_1 → 홍길동]
    end

    LEAK -- 통과 --> LLM[(외부 LLM)]
    LEAK -- 차단 --> STOP[전송 중단]
    LLM --> RESTORE
    RESTORE --> PATCH[Patcher<br/>SEARCH/REPLACE 적용<br/>테스트 수정 금지 정책]
    PATCH --> SBX[🐳 Docker Sandbox<br/>network none · cap-drop ALL<br/>read-only · 비루트 · 시간 제한]
    SBX --> VER{결과 검증<br/>기준 vs 수정 후<br/>JUnit 테스트 ID 비교}
    VER -- 실패 + 사유 --> COL
    VER -- 통과 --> PR[자동 PR<br/>원인 분석 · diff · 검증 결과 · 마스킹 통계]
    PR --> HUMAN[👀 개발자 리뷰 & 머지]
```

자세한 설계와 보안 위협 모델은 [`docs/architecture.md`](docs/architecture.md) 를 참고하세요.

### 구성 요소

| 모듈 | 경로 | 역할 |
|---|---|---|
| 마스킹 엔진 | `src/secure_autofix/masking/` | PII·시크릿 탐지, 토큰 치환/복원, 세션별 토큰 저장소 |
| 보안 프록시 | `src/secure_autofix/proxy/` | OpenAI 호환 HTTP 프록시 + 에이전트용 게이트웨이, 감사 로그 |
| 복구 에이전트 | `src/secure_autofix/agent/` | 실패 로그 분석, 컨텍스트 수집, 패치 파싱·적용, 재시도 루프 |
| 샌드박스 | `src/secure_autofix/sandbox/` | Docker 격리 실행 (로컬 개발용 LocalSandbox 포함) |
| PR 생성 | `src/secure_autofix/pr/` | 브랜치·커밋·push, GitHub PR 생성, PR 본문 재마스킹 |
| LLM 클라이언트 | `src/secure_autofix/llm/` | OpenAI 호환(OpenAI·vLLM·Ollama), Anthropic, 테스트용 Mock |

---

## 빠른 시작

```bash
git clone https://github.com/<YOUR_ID>/secure-autofix-pipeline.git
cd secure-autofix-pipeline
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest                    # 전체 테스트 (2026-12-15 기준 344개)
```

### 1) 마스킹 미리보기

```bash
secure-autofix mask examples/buggy_shop/shop/config.py
```
```python
# 운영 담당자: [NAME_1_3fa9c1] ([EMAIL_1_3fa9c1], [PHONE_1_3fa9c1])
PAYMENT_API_KEY = "[API_KEY_1_3fa9c1]"
DATABASE_URL = "[DB_URL_1_3fa9c1]"
```

토큰 끝의 6자리(`3fa9c1`)는 세션마다 무작위로 바뀝니다. 원래 코드에 `"[EMAIL_1]"` 같은 문자열이 있어도 실제 값의 토큰과 겹치지 않게 하기 위해서입니다.

팀원 이름처럼 미리 아는 이름은 문맥 없이도 가릴 수 있습니다.

```bash
secure-autofix mask --names-file team_names.txt some.log   # 한 줄에 이름 하나
secure-autofix repair ... --names-from-git                   # git 커밋 작성자 이름 자동 수집
```

### 2) 자동 복구 데모 (API 키 없이 Mock LLM 으로)

`examples/buggy_shop` 에는 버그 2개가 있는 쇼핑몰 코드와, 첫 시도는 일부만 고치고 두 번째 시도에서 완전히 고치는 Mock LLM 응답이 들어 있습니다. **재시도 루프**까지 확인할 수 있습니다.

```bash
# Docker 샌드박스 이미지 빌드 (최초 1회)
docker build -f docker/sandbox.Dockerfile -t secure-autofix-sandbox:py312 .

secure-autofix repair \
  --repo examples/buggy_shop \
  --test-cmd "python -m pytest -p no:cacheprovider" \
  --llm mock --mock-responses examples/buggy_shop/mock_responses.json \
  --sandbox docker \
  --dry-run-pr --pr-body-out pr_body.md
```
```
=== 결과: fixed (시도 2회) ===
검증 방식: JUnit 리포트 비교
  #1: FAIL  마스킹={'NAME': 2, 'EMAIL': 2, 'PHONE': 2, 'API_KEY': 1, 'DB_URL': 1}  사유=기준에서 실패하던 테스트가 아직 통과하지 않음: tests.test_discount::test_coupon_boundary (failed); 종료 코드 1
  #2: PASS  마스킹={'NAME': 2, 'EMAIL': 2, 'PHONE': 2, 'API_KEY': 1, 'DB_URL': 1}

--- 검증된 패치 ---
-    return round(price * percent / 100)
+    return round(price * (100 - percent) / 100)
-    return total > COUPON_THRESHOLD
+    return total >= COUPON_THRESHOLD
```

"고쳐졌다" 는 종료 코드가 아니라 **테스트 결과 비교**로 판정합니다. 수정 전(기준) 실행과 수정 후 실행의 JUnit 리포트를 테스트 ID 단위로 비교해서, 실패하던 테스트가 모두 통과하고 · 통과하던 테스트가 깨지지 않고 · 테스트 수가 줄지 않고 · skip 이 늘지 않아야 통과입니다. 그래서 `os._exit(0)` 이나 모듈 통째 skip 같은 꼼수 패치는 통과하지 못합니다. pytest 가 아닌 테스트 명령은 JUnit XML 을 `$AUTOFIX_REPORT_DIR` 에 쓰게 해야 하며, 그렇지 않으면 종료 코드로만 판정하고 결과와 PR 에 "구조화 검증 불가" 를 표시합니다.

Docker 가 없으면 `--sandbox local` (격리 없음, 개발용)로 실행할 수 있습니다.
GitHub 에서는 **Actions → Autofix Demo → Run workflow** 로 같은 데모를 돌리고 PR 본문을 Job Summary 에서 볼 수 있습니다.

### 3) 실제 LLM 으로 실행

```bash
export LLM_API_KEY=sk-...           # OpenAI 호환 API
export LLM_MODEL=gpt-4o-mini
secure-autofix repair --repo examples/buggy_shop --test-cmd "python -m pytest" --llm openai --sandbox docker --dry-run-pr

# 로컬 모델 (Ollama) — 데이터가 사외로 아예 나가지 않는 구성
secure-autofix repair ... --llm ollama --llm-base-url http://localhost:11434/v1
```

### 4) 보안 프록시 서버 (LLM Gateway)

개발자의 IDE·스크립트가 LLM 을 부를 때 base URL 만 바꾸면 모든 요청이 마스킹됩니다.

```bash
# 1) 관리자: 팀원별 프록시 키를 만들어 설정 (키가 없으면 모든 요청을 거부합니다)
PROXY_API_KEYS=$(openssl rand -hex 24),$(openssl rand -hex 24) LLM_API_KEY=sk-... docker compose up -d

# 2) 개발자: 주소와 키만 바꾸면 됨 (OpenAI SDK 는 OPENAI_API_KEY 를 Authorization: Bearer 로 보냄)
export OPENAI_BASE_URL=http://localhost:8080/v1
export OPENAI_API_KEY=<발급받은 프록시 키>
```
```bash
curl localhost:8080/v1/chat/completions -H "Authorization: Bearer $OPENAI_API_KEY" \
  -H "Content-Type: application/json" -H "X-Session-Id: dev-42" -d '{
  "model": "gpt-4o-mini",
  "messages": [{"role":"user","content":"담당자: 홍길동, 010-1234-5678 로그 분석해줘"}]
}'
# 외부 LLM 에는 "담당자: [NAME_1_…], [PHONE_1_…] 로그 분석해줘" 만 전송되고
# 응답 속 토큰은 원래 값으로 복원되어 돌아옵니다.
```

| 엔드포인트 | 설명 |
|---|---|
| `POST /v1/chat/completions` | OpenAI 호환. 마스킹 → 전달 → 복원. `stream=true` 지원 |
| `POST /v1/mask` | 마스킹 결과 미리보기 |
| `GET /healthz` | 헬스 체크 |

`X-Session-Id` 헤더가 같으면 여러 요청에 걸쳐 같은 값이 같은 토큰을 받습니다. 세션은 **프록시 키별로 분리**되므로 다른 사람이 세션 ID 를 알아도 내 원본 값을 꺼낼 수 없습니다.

- `messages` 외에는 `model`, `temperature`, `max_tokens` 같은 숫자 · 설정 필드만 통과시킵니다. `tools`, `response_format` 처럼 자유 텍스트가 들어가는 필드는 마스킹을 지원하기 전까지 400 으로 거부합니다.
- 스트리밍(`stream=true`)도 마스킹 · 복원됩니다. 토큰이 청크 경계에서 잘려도 잠시 버퍼에 모았다가 복원해서 내보냅니다.
- 요청 본문은 1MB(`PROXY_MAX_BODY_BYTES`)를 넘으면 413, 프록시 키마다 분당 60회(`PROXY_RATE_LIMIT`)를 넘으면 429 입니다.
- `EGRESS_MODE=local_only` 로 두면 LLM 클라이언트가 사설망 · localhost 외의 주소로는 요청을 보내지 못합니다. `ollama` 같은 이름은 실제로 DNS 를 조회해서 **모든 IP 가 사설망일 때만** 허용하고, 조회에 실패하면 막습니다. 검사와 연결 사이에 DNS 응답이 바뀌는 공격(DNS rebinding)까지 막으려면 이름 대신 IP 로 설정하세요. 송신 건수는 `/healthz` 에서 볼 수 있습니다.

### 5) 실제 LLM 으로 전체 흐름 보기 (Live Demo)

Actions → **Live Demo** → Run workflow. `examples/kr_signup`(제휴사 API에서 `+82` 형식으로 들어온 휴대폰 번호를 처리하지 못하는 가입 코드)를 실제 LLM이 고칩니다.

- 실행 화면 Summary에 **PR 본문**과 **외부 LLM으로 실제로 나간 프롬프트(마스킹 후)**가 함께 표시됩니다. 고객 이름 · 이메일 · 전화번호는 토큰으로, 구조 정보는 범례로 나갑니다.
- `llm = mock`이면 키 없이, `openrouter`면 `OPENROUTER_API_KEY` 시크릿으로 실행합니다. `legend`를 끄면 토큰만 보내는 비교도 할 수 있습니다.
- `open_pr`을 켜면 고친 결과로 이 저장소에 PR을 실제로 엽니다(설정 → Actions → General → "Allow GitHub Actions to create and approve pull requests" 필요). 수리 단계에는 GitHub 쓰기 권한이, PR 단계에는 LLM 키가 없습니다.
- 로컬에서는 `secure-autofix repair ... --save-outbound out/outbound.jsonl`로 같은 기록을 남길 수 있습니다.

### 6) 내 레포의 CI 에 붙이기

[`examples/workflows/autofix-on-failure.yml`](examples/workflows/autofix-on-failure.yml) 을 대상 레포의 `.github/workflows/autofix.yml` 로 복사하고, `LLM_API_KEY` 시크릿과 `AUTOFIX_REF` 변수(설치할 secure-autofix 의 **태그나 커밋 SHA**)를 등록하면 `CI` 워크플로가 실패할 때마다 복구 PR 이 열립니다. 테스트 명령과 샌드박스 이미지는 `AUTOFIX_TEST_CMD`, `AUTOFIX_SANDBOX_IMAGE` 변수로 바꿀 수 있습니다. 템플릿은 job 을 둘로 나눕니다: LLM 을 부르고 패치를 실행하는 `repair` job 은 읽기 권한만 갖고, 쓰기 권한은 LLM 키도 레포 코드 실행도 없는 `create-pr` job 에만 있습니다.

이 워크플로는 LLM 을 부르고 패치를 실행하는 **복구 단계에는 GitHub 토큰을 주지 않고**, 별도의 **PR 단계(LLM 키 없음)** 에서만 토큰으로 push · PR 을 만듭니다. 사용하는 GitHub Action 은 모두 커밋 SHA 로 고정되어 있습니다.

---

## 마스킹 대상

| 엔티티 | 예시 | 탐지 방식 |
|---|---|---|
| `NAME` | 홍길동, 김철수님 | 문맥 규칙(담당자:, ~님) + 성씨 검증, 이름 목록(`--names-file`, `--names-from-git`), NER 모델(선택) |
| `PHONE` | 010-1234-5678, +82-10-…, 02-555-1234 | 정규식 |
| `EMAIL` | user@acme.co.kr | 정규식 |
| `RRN` | 900101-1234567, 외국인등록번호 900101-5123456 | 정규식 + 생년월일 검증 |
| `CARD` | 4111-1111-1111-1111 | 정규식 + Luhn 체크섬 |
| `API_KEY` / `AWS_ACCESS_KEY` / `GITHUB_TOKEN` / `SLACK_TOKEN` / `GOOGLE_API_KEY` | sk-…, AKIA…, ghp_… | 정규식 (벤더별 접두사) |
| `JWT`, `PRIVATE_KEY`, `DB_URL` | eyJ…, -----BEGIN…, postgres://u:p@… | 정규식 |
| `SECRET` | `password = "Wq8#mZ2!"`, `export DB_PASSWORD=hunter2hunter2` | 키 이름 + 엔트로피 (환경변수 참조 · 타입 표기 · 속성 접근 등 코드는 제외) |
| `BEARER` | `Authorization: Bearer abcd…` | 정규식 |
| `URL_CREDENTIAL` | `https://admin:비밀번호@host` 의 비밀번호 | 정규식 (DB 주소는 `DB_URL` 이 통째로) |
| `BASIC_AUTH` | `Authorization: Basic YWRt…` | 정규식 (Authorization 문맥) |
| `ADDRESS` | 서울시 강남구 테헤란로 123 | 시/도 + 시/군/구 + 도로명 + 번호 |
| `BANK_ACCOUNT` | 계좌 110-123-456789 | `계좌` · `account` 문맥이 있을 때만 |
| `PASSPORT` | 여권번호 M12345678, M123A4567 | `여권` · `passport` 문맥이 있을 때만 |
| `BRN` | 사업자등록번호 116-82-00276 | 구분자 + 검증 자리(국세청 방식), 숫자 10자리만 있으면 `사업자` · `business` 문맥이 있을 때만 |
| `IP` | 10.0.3.12 | 정규식 (127.0.0.1 등 허용 목록) |

한 곳에서 잡힌 값은 같은 글자가 나오는 다른 곳도 같은 토큰으로 가립니다(문맥으로만 잡히는 값이 다른 줄에서 새지 않게). 같은 세션의 앞 메시지에서 잡힌 값도 뒤 메시지에서 가립니다. 기본은 6글자 이상인 값만 퍼뜨리지만, 이름은 2글자부터 퍼뜨리고 뒤에 조사 · 호칭이 붙은 경우(`홍길동이`, `홍길동님께`)도 가립니다. 다른 글자가 붙은 경우(`홍길동전`)는 다른 낱말로 보고 두며, 외부 전송 전 누출 검사도 같은 기준으로 이름을 확인합니다.
탐지는 전각 문자(`＠`, `０１０`)를 NFKC 로 정규화한 사본에서 하고, 결과 위치를 원문으로 되돌려 치환합니다.
이름 탐지에서 제외할 일반 명사(정보, 이메일, 주소 등)는 [`ko_name_stopwords.txt`](src/secure_autofix/masking/data/ko_name_stopwords.txt) 에서 관리합니다.

NER 모델 사용: `pip install -e ".[ner]"` 후 `--ner --ner-model <HuggingFace 모델>`.

---

## 수리 인지형 마스킹: 토큰 범례

값을 토큰으로만 가리면, **값 자체가 버그의 원인일 때** AI가 고칠 단서를 잃습니다. 예를 들어 테스트가 `normalize_phone("[PHONE_1_ab12cd]") == "[PHONE_2_ab12cd]"`로 바뀌면 입력이 `+82` 형식인지 알 수 없습니다.

그래서 `repair`는 토큰은 그대로 두고, 프롬프트 맨 위에 **개인정보가 아닌 구조 정보**만 범례로 붙입니다.

```
[Placeholder legend] Structural facts about the redacted values below. ...
PHONE_1_ab12cd: mobile; country code +82 written: yes; prefix 010; separators '-'; 12 digits; shape +82-10-NNNN-NNNN
RRN_1_ab12cd: shape YYMMDDGNNNNNN (no hyphen); 13 digits; birth date valid: yes; type domestic (G in 1-4); ...
CARD_1_ab12cd: brand mastercard; 16 digits; shape NNNN NNNN NNNN NNNN; Luhn valid: yes
```

- 넣는 것과 빼는 것(생년월일 · 성별 · 도메인 이름 등은 넣지 않음)은 [`docs/legend-attributes.md`](docs/legend-attributes.md)에 고정돼 있습니다.
- `repair`는 기본으로 켜져 있고(`--no-legend`로 끔), 프록시는 선택입니다(`--legend` 또는 `PROXY_LEGEND=1`).
- 토큰 형식 · 복원 · 남은 토큰 검사는 그대로입니다.

파일럿 결과(한국형 값 버그 8개 × 3회, 미리 정한 판단 규칙, [`docs/evaluation.md`](docs/evaluation.md) 3장):

| 모델 | 마스킹 없음 | 토큰만 | 토큰 + 범례 |
|---|---|---|---|
| Claude Haiku 5.5 — 성공률 (pass@1) | 1.000 | **0.500** | 1.000 |
| Claude Sonnet 5.5 — 성공률 / 출력 토큰 | 1.000 / 6,852 | 1.000 / **19,407** | 1.000 / 7,443 |
| Haiku — 일반 버그(QuixBugs 20개) | 1.000 | 1.000 | 1.000 |
| Gemini 3.5 Flash-Lite — 성공률 | 1.000 | **0.500** | 1.000 |
| Qwen 3.8 27B — 성공률 | 1.000 | **0.458** | 0.917 |

토큰만 쓰면 작은 모델은 수정을 거부하거나(Claude) 억지 패치를 내고(Gemini · Qwen), 큰 모델은 같은 버그를 2.8배 긴 추론으로 고칩니다. **이 손해는 세 회사의 작은 모델(Claude Haiku 5.5, Gemini 3.5 Flash-Lite, Qwen 3.8 27B) 모두에서 재현됐고**, 범례를 붙이면 마스킹하지 않았을 때와 비슷해집니다([사전 등록과 결과](docs/prereg/2026-12-12-xmodel-ablation.md)).

실제 공개 검증 코드(python-stdnum)를 기계적으로 변이한 [v2](benchmarks/repair/kvalue_v2/SPEC.md)에서는 **범례가 오히려 해로웠습니다**(Haiku 86%). 범례의 주민번호 검증 자리 판정이 대상 코드의 규칙과 달라, 모델이 "외국인 번호 규칙"을 지어냈기 때문입니다. 그 속성을 빼고(속성 v2) 새 표본 [v2b](benchmarks/repair/kvalue_v2b/SPEC.md)로 다시 재니 손해가 사라졌습니다. **범례는 틀리면 토큰보다 나쁘다**는 것도 결과의 일부입니다. 관련 연구 비교는 [`docs/related-work.md`](docs/related-work.md).

### 대역 검사 (선택 기능, 기본 꺼짐)

실패 로그에는 코드가 값을 **바꾼 모양**(버그가 구분자를 바꾼 번호, `json.dumps`의 `\uXXXX`, URL 인코딩, base64, 해시, 뒤 4자리)이 찍힙니다. 탐지기는 글자 모양으로 찾기 때문에 이런 **파생 값**을 놓칩니다.

`repair --standin-check 3`을 쓰면 샌드박스가 실패한 테스트를 **대역 값**(범례 한 줄이 같은 무작위 가짜 값)으로 3번 다시 돌립니다. 진짜 실행과 비교해 **진짜 값에 따라 바뀐 로그 구간**을 `[LOG_n]`으로 가립니다. 대역 값은 밖으로 나가지 않습니다.

- 범례가 "공개해도 되는 것 목록"이 되고, 대역 검사가 그 밖의 정보가 로그로 새는지 확인합니다.
- **관측이지 보장이 아닙니다.** 출력이 진짜와 같을 확률이 p인 누출은 k번 모두 같게 나와 p^k 확률로 놓칩니다. PR 본문의 "대역 검사" 표에 횟수와 결과를 남깁니다.
- 원리(입력을 바꿔 출력 차이로 유출 찾기)는 Privacy Oracle(CCS 2008) · Agrigento(NDSS 2017)에서 왔습니다.
- [사전 등록 실험](docs/prereg/2026-12-15-standin-check.md) 결과: 파생 값 누출 시험 20개 중 탐지기만으로는 19개가 샜고, 대역 검사로 3개로 줄었습니다(새로 뽑은 8개는 0개). 가리면 안 되는 출력은 하나도 가리지 않았습니다. 다만 실제 버그 43개 중 30%(주민번호 · 사업자번호 검증 코드)에서 대역이 테스트 결과를 바꿔 로그 대신 실패 테스트 목록만 보내게 됐고, 미리 정한 기준(25%)을 넘어 **기본값은 꺼짐**으로 둡니다.

---

## 평가

```bash
python scripts/eval_masking.py --show-errors        # dev, holdout 을 따로 출력
```

데이터는 두 벌입니다. **dev** 는 규칙을 만들고 고칠 때 보는 데이터, **holdout** 은 규칙 수정에 쓰지 않는 데이터입니다.

| 데이터셋 | 누출률 | 오탐률 |
|---|---|---|
| dev (51개) | 6.1% (2/33) | 0.0% (0/18) |
| holdout (35개), 규칙 수정 전 | 64.3% (9/14) | 28.6% (6/21) |
| holdout (35개), 규칙 수정 후 | **21.4% (3/14)** | **4.8% (1/21)** |

예전 README 에는 한 벌의 데이터로 "누출 0%, 오탐 0%" 라고 적었는데, 규칙을 만들 때 본 데이터로 잰 숫자라 실제와 달랐습니다. holdout 에서 남은 실패(문맥 없는 이름, `DB_PASS` 같은 키 이름, "관리자 권한")는 holdout 을 공정하게 유지하려고 일부러 고치지 않았습니다. CI 는 holdout 누출률 25% · 오탐률 10% 를 넘으면 실패합니다.

복구 성능 평가는 [`docs/evaluation.md`](docs/evaluation.md) 에 있습니다. Actions 의 "Eval (LLM)" 워크플로로 실행합니다(OpenRouter 키를 `OPENROUTER_API_KEY` 시크릿으로 등록, `suite`로 버그셋 · 조건 선택: `quixbugs`, `quixbugs_c5`, `kvalue`, `kvalue_v1`, `kvalue_v2`, `kvalue_v2b`, `kvalue_v1_ablation`, `kvalue_v1_standin`, `kvalue_v1_misconception`). 실행 기록에는 무효였던 실행과 하네스 결함(카나리 흔적 유출, 수정 완료)도 그대로 남겨 두었습니다. 실험마다 조건 · 모델 · 판정 규칙을 실행 전에 [`docs/prereg/`](docs/prereg/)에 커밋합니다.

지금까지의 복구 실험 결과 (자세한 숫자와 판정은 evaluation.md 5~8장):

| 실험 | 결과 |
|---|---|
| 일반 버그 (QuixBugs 20개, Haiku) | 마스킹 없음 · 토큰 · 토큰+범례 모두 60/60. 범례 비용은 입력 토큰 +8% |
| 값이 원인인 버그 (kvalue v1 8개, 세 회사 작은 모델 3개) | 토큰만 쓰면 최종 성공률 46~75%로 하락(세 모델 모두 재현). 범례를 붙이면 92~100% |
| 범례 속성 빼기 | 모양 · 길이만 준 범례(C6)도 전체 범례와 같은 수준 |
| 오해 가설 (교정 문구 C2n · 변수형 C2v) | 모델마다 판정이 갈림 → 종합 결론 없음. 세 모델 모두를 회복시킨 것은 C6뿐 |
| 대역 검사 (파생 값 누출) | 시험 세트 누출 19/20 → 3/20. 실제 버그 30%에서 로그 대신 실패 목록만 보내게 돼 기본 꺼짐 |

> ⚠️ holdout 도 우리 팀이 썼기 때문에 완전히 독립된 데이터는 아닙니다. 최종 보고서에는 규칙을 보지 않은 사람이 실제 CI 로그 · 코드 주석에서 모은 샘플로 다시 재는 것을 권장합니다.

---

## 보안 설계 요약

- **전송 직전 재확인**: 마스킹 후 "이미 탐지한 원본 값이 전송 데이터에 남아 있는지" 한 번 더 확인하고, 남아 있으면 전송을 막습니다. 탐지기가 **처음부터 놓친 값은 이 검사로도 잡지 못합니다** (탐지 정확도가 근본 한계).
- **프록시 인증**: 팀원별 키가 없으면 401. 세션 토큰 저장소는 키별로 분리.
- **외부 송신 허용 목록**: LLM 클라이언트는 설정한 LLM 주소 외에는 요청을 보내지 못합니다 (`EGRESS_MODE`).
- **원본 값은 메모리에만**: 감사 로그에는 엔티티 개수와 키를 섞은 HMAC 지문만 기록합니다 (솔트 없는 해시는 전화번호처럼 경우의 수가 적은 값이 역산되므로).
- **아티팩트 재마스킹**: PR 본문뿐 아니라 결과 JSON(`--output`)도 다시 가린 뒤 저장합니다.
- **레포 시크릿 검사**: `secure-autofix scan` 으로 커밋 · CI 단계에서 키 · 토큰이 레포에 들어가는 것 자체를 막습니다. 찾은 값은 앞 4글자만 출력하고, 일부러 넣은 가짜 값은 줄 끝에 `pii-ok` 를 적습니다.
- **샌드박스 격리**: `--network none`, `--cap-drop ALL`, `no-new-privileges`, `--read-only`, 비루트(uid 1000), 메모리·CPU·PID·시간 제한. 원본 레포가 아닌 **복사본**을 마운트합니다.
- **결과 기반 검증 (주 방어선)**: 종료 코드가 아니라 기준 · 수정 후 JUnit 리포트를 테스트 ID 단위로 비교합니다. 강제 종료 · skip · 테스트 수 줄이기로는 통과할 수 없습니다.
- **테스트 실행 조작 방어**: 매 실행마다 숨겨진 무작위 이름의 "반드시 실패하는 테스트"(카나리)를 넣어, 이게 통과로 나오면 조작으로 거부합니다. 또 패치에 pytest 내부 · 강제 종료 · `atexit` 같은 코드가 추가되면 거부합니다. 테스트 대상 코드가 테스트와 같은 프로세스에서 도는 한 **완벽한 차단은 불가능**하므로, 마지막 방어선은 사람의 리뷰입니다 ([architecture.md 3.2](docs/architecture.md)).
- **검증이 약하면 draft PR**: 리포트 없이 종료 코드만으로 판정했거나 위험 코드 경고를 무시한 경우, PR 을 draft + `autofix-unverified` 라벨로 올립니다. 무한 루프 버그도 리포트가 남도록 테스트별 시간 제한(pytest-timeout)을 자동으로 붙입니다.
- **테스트 조작 금지 (보조 방어선)**: 테스트 파일 · `conftest.py` · CI · 테스트 실행 설정(`pytest.ini`, `.pytest.ini`, `pyproject.toml`, `setup.cfg`, `Makefile`, `.coveragerc` 등) · 인터프리터 자동 실행 파일(`sitecustomize.py`, `*.pth`) · 의존성 파일(`requirements*.txt`, `setup.py`) · Docker 설정 수정을 거부합니다. 새 파일 생성은 `--allow-new-files` 없이는 금지, 심볼릭 링크를 통한 수정도 거부합니다. 대신 **의존성 버그는 에이전트가 고칠 수 없다**는 트레이드오프가 있습니다 (샌드박스는 네트워크가 막혀 있어 의존성을 바꿔도 검증할 수 없음).
- **샌드박스 환경 변수 차단**: 패치된 코드는 `GITHUB_TOKEN`, `LLM_API_KEY` 등을 볼 수 없습니다. CI 에서는 Docker 가 없을 때 격리 없는 실행으로 넘어가지 않습니다.
- **샌드박스 파일 권한**: 복사본의 원래 권한(실행 비트 포함)을 유지하고, 누구나 쓸 수 있는 파일을 만들지 않습니다. 컨테이너는 root 가 아닌 사용자로 돌고, 필요하면 gVisor(`--runtime runsc`) · seccomp 프로필 · ulimit 을 추가할 수 있습니다.
- **CI 워크플로 보안**: 포크에서 온 실행은 무시하고, 외부 입력은 환경 변수로만 넘기며(쉘 인젝션 방지), 모든 Action 은 커밋 SHA 로 고정합니다. checkout 은 토큰을 디스크에 남기지 않고, 복구 단계와 PR 단계의 비밀값을 분리합니다.
- **경로 탈출 금지**: `../`, 절대 경로, `.git/` 수정 차단.
- **PR 본문 재마스킹**: LLM 의 원인 분석에 복원된 민감정보가 섞여도 PR 본문에는 다시 가려서 올립니다.
- **Human-in-the-loop**: 자동 머지·배포는 하지 않습니다.

---

## 프로젝트 구조

```
secure-autofix-pipeline/
├── src/secure_autofix/
│   ├── masking/      detectors.py  masker.py  vault.py
│   ├── proxy/        gateway.py  app.py  limits.py
│   ├── agent/        collector.py  prompts.py  patcher.py  repair_loop.py  verify.py
│   ├── sandbox/      runner.py
│   ├── pr/           github_pr.py
│   ├── llm/          clients.py  egress.py
│   ├── scan.py       # 레포 시크릿 검사
│   └── cli.py
├── tests/                      # 단위 + 통합 + Docker E2E 테스트
├── examples/
│   ├── buggy_shop/             # 데모용 버그 프로젝트 + Mock LLM 응답
│   └── workflows/              # 대상 레포용 GitHub Actions 템플릿
├── benchmarks/                 # pii_dev.jsonl, pii_holdout.jsonl (repair/ 는 내려받아 생성)
├── scripts/                    # eval_masking.py, eval_repair.py, fetch_quixbugs.py, summarize_eval.py
├── docker/                     # sandbox / proxy Dockerfile
├── docker-compose.yml
└── docs/                       # 아키텍처, 로드맵
```

## 감사의 말

이름 목록 기반 가리기, 외부 송신 허용 목록, 복원되지 않은 토큰 검사, 레포 시크릿 검사(`pii-ok` 표시)는 [Teamproject_6 (CNE)](https://github.com/dlwodns/Teamproject_6) 의 개인정보 가리기 · 송신 제한 설계를 참고해 이 프로젝트에 맞게 다시 구현했습니다.

## 연결 분야

- **DevSecOps** — 개발·보안·운영을 하나의 자동화 파이프라인으로
- **LLMOps / AI 보안** — LLM Gateway, AI Guardrail
- **자동 프로그램 수리 (APR)** — LLM 기반 패치 생성 + 테스트 기반 검증
- **NLP (NER)** — 한국어/영어 개체명 인식으로 PII 탐지
- **컨테이너 / 클라우드 인프라** — Docker 격리, GitHub Actions CI/CD

## 한계와 향후 과제

- `tools` · `response_format` 필드는 아직 마스킹하지 못해 거부합니다.
- 테스트 실행 조작 방어(카나리 · 패치 내용 검사)는 우회 표기를 쓴 악성 패치까지 완벽히 막지는 못합니다 (사람 리뷰 필요).
- 속도 제한은 프로세스 메모리 기반이라 프록시를 여러 대 띄우면 대수만큼 늘어납니다.
- LLM 복구 실험은 아직 파일럿 규모입니다(버그 8~24개, 세 회사 4개 모델). 버그셋을 키우고 팀 밖 사람이 만든 버그로 다시 재야 합니다.
- 범례는 구조 정보(형식 · 유효성)를 외부로 보냅니다. 재식별 위험 평가는 아직 하지 않았습니다.
- 버그 코드가 만든 **파생 값**(예: 전화번호가 망가진 `'821-0345-67890'`)은 형식이 달라 탐지기가 잡지 못하고 실패 로그로 나갈 수 있습니다. 대역 검사(`--standin-check`)로 크게 줄일 수 있지만, 검증 코드가 범례에 없는 성질을 보면 로그 대신 실패 테스트 목록만 보내게 됩니다(evaluation.md 7장).
- 샌드박스의 작업 폴더(레포 복사본)에는 크기 제한이 없어, 악성 패치가 실행 중에 러너 디스크를 채울 수 있습니다(E5 공격 15개 중 유일하게 뚫림, evaluation.md 9장).
- 마스킹은 탐지한 것만 가립니다. 탐지기가 놓친 값은 그대로 나갑니다 (레포 시크릿 검사 · 이름 목록으로 보완).
- 문맥 없이 등장하고 이름 목록에도 없는 한국어 이름은 규칙으로 잡기 어렵습니다 → 한국어 NER 모델 파인튜닝이 다음 단계입니다.
- 현재 샌드박스 기본 이미지는 Python 프로젝트 기준입니다. 다른 언어는 이미지와 `--test-cmd` 만 바꾸면 됩니다.

## License

MIT
