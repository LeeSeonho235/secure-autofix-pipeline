# 아키텍처 & 보안 설계

## 1. 전체 시퀀스

```mermaid
sequenceDiagram
    autonumber
    participant CI as GitHub Actions
    participant AG as Repair Agent
    participant GW as Secure Gateway
    participant LLM as 외부 LLM
    participant SB as Docker Sandbox
    participant GH as GitHub

    CI->>AG: CI 실패 (workflow_run: failure)
    AG->>SB: 기준 테스트 실행 → 실패 로그 + 기준 JUnit 리포트 확보 (--failure-log 를 받아도 항상 실행)
    AG->>AG: 로그에서 파일 경로 추출 + import 추적 → 컨텍스트 구성
    loop 최대 N회
        AG->>GW: 프롬프트 (로그 + 소스 코드)
        GW->>GW: PII/시크릿 탐지 → 토큰 치환 → 누출 검사
        GW->>LLM: 마스킹된 프롬프트만 전송
        LLM-->>GW: 원인 분석 + SEARCH/REPLACE 패치 (토큰 포함)
        GW-->>AG: 토큰 → 원본 복원
        AG->>AG: 정책 검사 (테스트/CI 수정·경로 탈출 금지) 후 복사본에 적용
        AG->>SB: 복사본으로 테스트 실행 (네트워크 차단)
        SB-->>AG: 종료 코드 + JUnit 리포트
        AG->>AG: 기준 리포트와 테스트 ID 단위 비교
        alt 검증 통과
            AG->>AG: 종료
        else 검증 실패
            AG->>AG: 실패 사유 + 로그 → 다음 시도 프롬프트에 피드백
        end
    end
    AG->>AG: PR 번들 저장 (이 단계에는 GitHub 토큰 없음)
    AG->>GH: [별도 단계, LLM 키 없음] autofix/* 브랜치 push + PR 생성 (본문 재마스킹)
    GH-->>CI: 개발자 리뷰 → 머지
```

## 2. 마스킹 엔진

### 2.1 탐지 파이프라인

1. **RegexDetector** — 형식이 정해진 값. 오탐을 줄이기 위해 검증 함수 사용
   (카드: Luhn 체크섬, 주민번호: 월/일 범위, IP: 루프백 허용 목록).
2. **KeyValueSecretDetector** — `password=`, `token:` 등 키 이름으로 시크릿 추정.
   `os.getenv(...)`, `${VAR}`, `settings.X` 같은 *참조*는 제외하고, 섀넌 엔트로피 2.5 미만은 버림.
3. **KoreanNameContextDetector** — "담당자: 홍길동", "김철수님" 처럼 문맥이 있는 2\~3자 이름.
   첫 글자가 성씨인지 확인하고 "고객님/팀장님" 같은 일반 명사는 제외.
4. **NERDetector (선택)** — HuggingFace token-classification 모델. 문맥 없는 이름 탐지용.

### 2.2 겹침 해소

같은 구간을 여러 탐지기가 잡으면 `(엔티티 우선순위, 점수, 길이)` 순으로 하나만 남긴다.
예: `postgres://admin:pw@10.0.0.1/db` 안의 IP 보다 `DB_URL` 전체를 우선.

### 2.3 토큰 일관성

`TokenVault` 는 `(엔티티, 값) → 토큰` 을 세션 단위로 유지한다.
- 같은 값은 항상 같은 토큰 → LLM 이 "같은 사람/같은 키" 관계를 이해할 수 있음
- 재시도 루프 전체에서 같은 vault 사용 → 이전 시도 diff 에 나온 토큰과 새 프롬프트의 토큰이 일치
- LLM 이 토큰이 포함된 코드 줄을 수정해도, 복원 후 원본 파일과 정확히 매칭됨 (`tests/test_pipeline.py::test_patch_with_tokens_is_restored`)

### 2.4 전송 직전 재확인과 한계

전송 직전에 "vault 에 등록된(= 이미 탐지한) 원본 값(4자 이상)이 전송 텍스트에 그대로 있는지" 검사하고 있으면 `PermissionError` 로 차단한다.
이 검사는 마스킹 코드의 버그(치환 누락)를 잡기 위한 것이고, **탐지기가 처음부터 놓친 값은 잡지 못한다.**
그 빈틈은 (1) 이름 목록 탐지, (2) 레포 시크릿 검사(`secure-autofix scan`)로 애초에 비밀값이 레포에 들어가지 않게 하는 것, (3) NER 로 보완한다.

### 2.5 토큰 형식

`[엔티티_번호_세션태그]` (예: `[EMAIL_1_3fa9c1]`). 태그는 vault 마다 무작위 6자리 hex 다.
태그가 없으면 원본 코드에 이미 있는 `"[EMAIL_1]"` 리터럴이 복원 단계에서 실제 이메일로 바뀌는 문제가 생긴다.
LLM 이 괄호를 빼거나 `_` 를 공백으로 바꾼 토큰은 복원되지 않으므로, 복원 후에 세션 태그가 남아 있는 조각 수(`leftover_tokens`)를 세어 경고한다.

## 3. 복구 에이전트

| 단계 | 구현 | 설계 이유 |
|---|---|---|
| 컨텍스트 수집 | traceback/`path:line` 파싱 + import 2단계 추적 | 버그는 테스트 파일이 아닌 import 대상에 있는 경우가 대부분 |
| 출력 형식 | SEARCH/REPLACE 블록 | 전체 파일 재작성보다 토큰 절약, 의도치 않은 변경 감소 |
| 적용 | 정확 일치 → 공백 무시 일치 → 실패 | LLM 의 들여쓰기 실수 허용, 중복 일치는 거부 |
| 검증 (주 방어선) | 기준 · 후보 JUnit 리포트를 테스트 ID 단위로 비교 (아래 3.1) | 종료 코드만 보면 `os._exit(0)` 한 줄로 "통과" 가 된다 |
| 정책 (보조 방어선) | 테스트 · conftest · CI · 테스트 실행 설정 · 인터프리터 자동 실행 파일 · 의존성 · Docker 파일 수정 금지 (모든 깊이, 대소문자 무시), 새 파일 금지(`--allow-new-files`), 심볼릭 링크 거부 + 실제 경로 재검사 | 검증을 우회하는 설정 변경 차단. 대가로 의존성 버그는 못 고침 |
| 재시도 | 이전 diff + 검증 실패 사유 + 로그를 다음 프롬프트에 포함, 원본에서 다시 시작 | 누적 오류 방지, 다른 접근 유도 |

### 3.1 결과 기반 검증

샌드박스는 실행마다 빈 `.autofix-report/` 폴더를 새로 만들고(레포에 미리 넣어둔 가짜 리포트는 삭제) 경로를 `$AUTOFIX_REPORT_DIR` 로 넘긴다.
pytest 명령이면 `--junitxml="$AUTOFIX_REPORT_DIR/junit.xml"` 이 자동으로 붙는다. 다음을 **모두** 만족해야 "고쳐짐":

1. 후보 리포트가 존재하고 파싱됨
2. 기준에서 실패/에러였던 테스트가 모두 후보에서 통과 (수집 단계 에러는 사라지고 실패가 없으면 인정)
3. 기준에서 통과하던 테스트가 실패하거나 사라지지 않음
4. 실행된 테스트 수가 줄지 않음
5. skip + xfail 수가 늘지 않음
6. 종료 코드 0

JUnit 을 만들지 않는 실행기는 종료 코드로만 판정하고, CLI · 결과 JSON · PR 본문에 "구조화 검증 불가" 를 표시한다.

### 3.2 테스트 실행 조작 방어 (v0.4)

테스트 대상 코드는 pytest 와 같은 프로세스에서 돌기 때문에, 한 줄로 테스트 실행 자체를 바꿀 수 있다
(예: `_pytest.python.Function.runtest = lambda self: None` → 모든 테스트가 실행 없이 '통과', 리포트 · 테스트 수 · 종료 코드 모두 정상).
그래서 서로 다른 것을 잡는 두 장치를 함께 쓴다.

| 장치 | 방법 | 잡는 것 | 못 잡는 것 |
|---|---|---|---|
| 카나리 테스트 | 실행마다 샌드박스 복사본에만 무작위 이름(`test_<hex>`)의 반드시 실패하는 테스트를 pytest 플러그인(`-p`)으로 덧붙임. 후보에서 실패가 아니면 거부. 출력에서 지워 LLM · 로그 · PR 에 노출 안 함 | 테스트 실행 전체 조작, 리포트 위조, 종료 코드 위장 | 실패하던 테스트만 골라 조작 (카나리는 정상 실행되므로) |
| 패치 내용 검사 | 추가된 줄에 pytest 내부, 강제 종료, atexit, sys.modules · importlib, builtins, settrace · 프레임 탐색, signal, 리포트 경로 접근이 있으면 거부 (`--allow-risky-code` 면 경고 + draft PR) | 위 두 경우 모두 (특정 테스트만 노린 조작 포함) | 문자열을 쪼개 쓰는 등 우회 표기 |

테스트로 고정한 것: 6가지 조작 패치가 패치 검사에서 거부됨, 패치 검사를 꺼도 그중 5가지는 결과 검증 · 카나리가 거부함,
"실패하던 테스트만 노린 조작" 은 패치 검사 없이는 통과함(알려진 한계, 그래서 기본값이 차단).

**한계**: 두 장치 모두 작정한 우회를 완전히 막지는 못한다. 자동 검증은 꼼수를 걸러내는 필터이고, 최종 방어선은 사람의 리뷰다.

### 3.3 검증이 약한 PR

다음 경우 PR 을 **draft** 로 올리고 `autofix-unverified` 라벨과 본문 상단 경고를 붙인다.
- 리포트를 얻지 못해 종료 코드만으로 판정한 경우 (pytest 가 아닌 실행기 등)
- `--allow-risky-code` 로 위험 코드 경고를 무시하고 통과한 경우

무한 루프 버그 때문에 리포트를 못 얻는 일을 줄이려고, pytest 명령에는 테스트별 시간 제한
`-o timeout=N`(pytest-timeout, 기본 = 샌드박스 제한의 1/10, 2\~30초)을 자동으로 붙인다.

## 4. 샌드박스 위협 모델

| 위협 | 대응 |
|---|---|
| 패치된 코드가 시크릿을 외부로 전송 | `--network none` |
| 호스트 파일 변조 | 레포 **복사본**만 마운트, `--read-only` 루트 FS, `/tmp` 만 tmpfs |
| 권한 상승 | `--cap-drop ALL`, `--security-opt no-new-privileges`, 비루트 사용자 (호스트가 일반 사용자면 같은 uid, root 면 uid 1000 + 소유권 이전) |
| 공유 러너의 다른 사용자 | 임시 폴더 0700, 원래 권한 비트 유지, 누구나 쓰기(o+w) 없음 |
| 무한 루프 / fork bomb / 메모리 폭주 / 파일 폭주 | 실행 시간 제한 + `docker kill`, `--pids-limit`, `--memory`(swap 포함), `--cpus`, `--ulimit nofile`(기본 1024), 선택 `--ulimit fsize` |
| 비밀 환경 변수 탈취 | Docker: 환경 변수를 넘기지 않음. Local: PATH 등 안전한 변수만 전달 |
| 원본 레포 오염 | 검증 통과 전에는 원본 작업 트리를 건드리지 않음 (`apply_result` 는 PR 직전에만 호출) |

검증 결과 (이 레포에서 실제로 실행):
```
NET: blocked OSError     # 외부 연결 불가
uid 1000                 # 비루트
ROOTFS: read-only        # 루트 파일시스템 쓰기 불가
timeout: True 5.1        # 무한 루프 5초에 강제 종료
```

> 더 강한 격리가 필요하면 `--runtime runsc`(gVisor), `--seccomp-profile <json>` 옵션을 쓴다.
> Firecracker 기반 microVM 으로 바꾸려면 `DockerSandbox.build_command` 를 교체하면 된다.

## 5. PR 단계

- 브랜치: `autofix/<UTC 타임스탬프>-<세션ID>`
- 본문: 원인 분석, 변경 파일, 시도별 결과 표, 최종 테스트 로그, 마스킹 통계
- 본문은 GitHub 에 영구히 남으므로 **다시 마스킹**한다 (LLM 이 분석에 키를 인용하는 경우 대비)
- `autofix` 라벨 부착, 자동 머지 없음
- `autofix/*` 브랜치의 CI 실패에는 반응하지 않음 (무한 루프 방지)
- 비밀값 분리: 복구 단계(LLM 키 O, GitHub 토큰 X)는 `--pr-bundle` 로 번들만 저장하고,
  PR 단계(GitHub 토큰 O, LLM 키 X)가 `secure-autofix create-pr` 로 올린다. 번들 경로는 정책으로 다시 검사한다.
- push 인증은 그 push 한 번에만 `GIT_CONFIG_*` 환경 변수로 넘긴다 (명령줄 인자 · `.git/config` 에 남지 않음)
- 대상 레포용 템플릿은 secure-autofix 를 `AUTOFIX_REF`(태그 · 커밋 SHA)로 고정 설치하고, 모든 Action 을 커밋 SHA 로 고정한다

## 6. 보안 프록시 운영

| 위협 | 대응 |
|---|---|
| 남의 세션 토큰으로 원본 복원 | 프록시 키 인증, 세션 저장소를 (키, 세션 ID) 로 분리 |
| 거대한 요청으로 CPU 소모 | 본문 상한 `PROXY_MAX_BODY_BYTES` (기본 1MB) → 413 |
| 과도한 호출 | 키별 토큰 버킷 `PROXY_RATE_LIMIT` (분당, 기본 60) → 429. 메모리 기반이라 다중 인스턴스에서는 대수만큼 늘어남 |
| 스트리밍 중 토큰이 청크 경계에서 잘림 | 마지막 `[` 이후 닫히지 않은 부분(최대 64자)을 버퍼에 남겼다가 복원 |
| `local_only` 인데 이름이 공인 IP 로 해석됨 | 이름은 DNS 조회 후 모든 IP 가 사설망일 때만 허용, 조회 실패 시 차단, 30초 캐시 |
| DNS rebinding (검사 후 응답이 바뀜) | **미해결**: 연결 IP 고정이 필요. 이름 대신 IP 로 설정하면 위험 없음 |
