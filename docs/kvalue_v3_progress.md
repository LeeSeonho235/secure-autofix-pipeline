# kvalue_v3 인수인계 · 2026-12-16 KST

## 현재 상태 · 5단계 무과금 검증 완료, 개인 PC의 Linux 준비 대기

[5단계 보고서와 설치·승인 절차](kvalue_v3_phase5_report.md) · [종료 사유 추가 등록](prereg/2026-12-16-kvalue-v3-finish.md) · [검증 SHA](https://github.com/LeeSeonho235/secure-autofix-pipeline/commit/0fec7983668fb57fdb25151e78e0e5924c83fc2c) · [Actions](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49607518825) · [검증 기록](prereg/results/2026-12-16-kvalue-v3-phase5/run.json)

- `8a80d64`에서 본문이 있는 비정상 종료 7종을 수락하는 문제를 재현했다. `43dd3b7`에서 판정을 추가 등록하고 `0fec798`에서 수정했다. 정상 종료 텍스트만 수리기로 넘긴다. `length`와 `content_filter`는 실패와 정책 차단으로 분모에 남기고, 확인된 비용은 오류 응답에서도 보존한다.
- [독립 호환성 검사](../scripts/check_kvalue_v3_provider.py)는 기본 dry-run이다. `--simulate`는 별도 모의 요청 1회로 끝난다. `new --live --limit 1`은 본실험 첫 슬롯을 사용하므로 연결 확인에 쓰지 않는다. **실제 요청 0회, 지출·보류 0달러, 실모델 관측 없음.** 본실험 예산 2달러는 검토안이다.
- Windows 관련 테스트 174개 통과, Linux 전용 1개 제외. Ubuntu의 5단계 테스트 122개 통과. Docker 격리, ext4 SQLite 배타 잠금·재개, 서로 다른 두 실험의 미승인 템플릿과 ZIP·JSON 4개 해시를 대조했다. 기존 84개 합성 실행은 반복하지 않았다.
- PC의 CPU 가상화는 켜져 있으나 WSL과 가상 머신 플랫폼이 비활성이고 Ubuntu·Docker가 없다. Windows 설정 변경, 설치, 재부팅, 실제 승인 파일 작성은 하지 않았다. 영속 호스트의 설치와 무과금 점검, 호환성 검사 별도 승인, 검사 결과 검토, 본실험 별도 승인이 남았다.

## 4단계 기록

[4단계 보고서·실행 절차](kvalue_v3_phase4_report.md) · [추가 사전등록](prereg/2026-12-16-kvalue-v3-live.md) · [검증 SHA](https://github.com/LeeSeonho235/secure-autofix-pipeline/commit/77120795e1ffd4dbe4dc4b67b52a050a0672a851) · [최종 Actions 실행](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49589044789) · [다운로드 집계](prereg/results/2026-12-16-kvalue-v3-phase4/recheck/phase4.json)

- 시작점 `f34aae6`에서 `d0bf1f3`에 조건을 추가 등록했다. `813bbcd`에서 [전용 실행기](../scripts/run_kvalue_v3.py), [제공사·토큰 한도](../scripts/kvalue_v3/openrouter.py), [선점 장부](../scripts/kvalue_v3/ledger.py)와 합성 검증을 연결했다. `7712079`에서 공개 검사 장애 뒤의 추가 요청과 로컬 송신 금지 시의 잘못된 과금 집계를 차단했다. **실제 API 요청 0회, 지출 0달러, 실제 연구 결과 없음.**
- OpenRouter `anthropic/claude-haiku-5.5`와 `claude-on-aws`를 고정했다. 입력 추정 한도 32,768, 출력 상한 8,192, 요청당 최대 추정 0.0073728달러다. 합성 예산 1달러는 실제 승인액이 아니다. 유료 실험에는 별도 승인이 필요하다.
- Windows 194개 통과, Linux 전용 1개 제외. 최종 Ubuntu Job의 테스트 97개 통과. 첫 러너 17개 저장 후 다음 러너가 17개 재사용·67개 추가, 다시 재개해 84개 재사용·신규 요청 0회를 확인했다. 135회 모의 요청과 별도 Docker 3건은 `synthetic=true`다. [검증 이력과 해시](prereg/results/2026-12-16-kvalue-v3-phase4/recheck/run.json)에 ZIP·내부 DB·JSON·이미지 ID를 기록했다.
- [처음 실행](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49588046975)과 최종 실행 모두 성공했다. 개발 브랜치에만 일반 push했고 main·팀원 브랜치·PR·Secrets·기존 데이터·기존 평가 워크플로에는 변경이 없다. GitHub 호스팅 러너의 artifact 복원은 합성 실험에만 사용한다. 유료 모드는 GitHub Actions에서 거부한다.

## 3단계 기록

[브랜치](https://github.com/LeeSeonho235/secure-autofix-pipeline/tree/feat/kvalue-v3-external-benchmark) 원격 push와 [Run 49579121998](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49579121998) 실증 검증을 완료했다. **검증한 커밋은 `9faf08a4ab5106bad16d5fb9df5adaef8e9f5517`이다.** 이후 보고서와 실행 증거는 별도 커밋으로 관리한다. main·다른 브랜치 변경, PR·병합, 모델 연결, 유료 호출은 없었다.

- [3단계 보고서](kvalue_v3_phase3_report.md)와 [판정 기준 보완](prereg/2026-12-16-kvalue-v3-infra.md)을 먼저 읽는다. 본문에 나오는 1·2단계 SHA는 기존 로컬 값이다. 개인 이메일을 보호하기 위해 기존 이력을 `refs/local-backups/kvalue-v3-prepublish`에 보관하고, 각 파일 트리가 동일한 noreply 이력을 게시했다. 원본과 게시 SHA의 대응표는 보고서에 있다. 로컬 Git 설정 자체는 바꾸지 않았으므로 다음 커밋도 공개용 주소인지 확인한다.
- 통신 오류는 후속 패치 성패와 관계없이 `infra_error`로 판정한다. 과금 불확실 시 즉시 중단하고 재전송하지 않는다. `api_requests`, `valid_responses`, `uncertain_requests`를 분리했다. `run_rates`에서 전체 실행 대비 실패와 공개 통과 후 Hidden 판정 가능 패치 대비 실패를 구별한다. 관련 로컬 테스트 91개가 통과했다.
- Ubuntu 24.04에서 Docker 이미지 빌드와 검증 Job이 첫 시도에 성공했다. [실제 artifact의 summary.json](prereg/results/2026-12-16-kvalue-v3-linux-docker/summary.json)과 [Run·Job·해시 기록](prereg/results/2026-12-16-kvalue-v3-linux-docker/run.json)을 보관했다. ZIP과 JSON 양쪽 SHA-256, 이미지 ID, 실행 SHA를 대조했다.
- 양쪽 환경에서 공개 oracle 28/28, 정답 Hidden 35/35, 불완전 패치 공개 23/23, 오답 검출 7/7, Hidden 실패 9개가 일치했다. 실제 모델 성능은 아직 측정하지 않았다. `kvalue-v3.yml`은 수동 실행과 해당 개발 브랜치의 관련 파일 push를 지원한다. 보고서와 Linux 산출물만 올리면 재검증 대상에서 제외된다.

## 2단계 기록 · 2026-12-16

브랜치 `feat/kvalue-v3-external-benchmark`에서 `087bc4c`를 이어 개발했다. [2단계 보고서](kvalue_v3_phase2_report.md)와 [명령·데이터 계약](kvalue_v3/README.md)을 먼저 읽는다. 기존 공개 자료와 사전 등록, 팀원의 코드와 워크플로를 보존했다. push, PR, Actions, 모델 연결, 유료 호출은 하지 않았다.

| 로컬 커밋 | 작업과 확인 결과 |
|---|---|
| `3bbe230` | [추가 사전 등록](prereg/2026-12-15-kvalue-v3-hidden.md)과 [별도 검사 35개](../benchmarks/repair/kvalue_v3_hidden/) 고정 |
| `beb4fd8` | [84개 계획](prereg/results/2026-12-15-kvalue-v3-hidden/plan.json), SQLite 선점·재개, 7·4·6건 버그 단위 분석 |
| `99da627` | [전용 CLI](../scripts/eval_kvalue_v3.py), 공개 수리와 최종 별도 채점 분리, 전송 전 계측, [JSON Schema](kvalue_v3/results.schema.json), [합성 예시](kvalue_v3/synthetic.json) |
| `3714f83` | [수동 Linux 검증 워크플로](../.github/workflows/kvalue-v3.yml), 고정 Docker 빌드 정의와 집계 검증기 |

- [Windows 프로세스 검사](prereg/results/2026-12-15-kvalue-v3-hidden/hidden.json)에서 정답 35/35 통과, 의도적인 오답 7개는 공개 23/23 통과 후 별도 검사 9개 실패로 7개 전부 검출했다. NameEmail은 공개 2/2 통과, 별도 2/3 실패다. **모델 복구율·과적합률은 미측정이다.**
- [무과금 점검](prereg/results/2026-12-15-kvalue-v3-hidden/dry-run.json)은 84건 완료, 재개 시 신규 실행 0건이다. 로컬 미리보기에서 C0 의도 공개 72건, 나머지 원문 잔존 0건, C2v 미변환 9개, C6 구조 75줄이다. 실제 로그나 모델의 재시도 중 노출로 일반화하지 않는다.
- 새 pytest 67개 통과, 변경 코드 Ruff 통과. Windows에서 Docker 사용 불가로 Linux Docker·Actions는 미확인이다. 1단계 oracle과 2단계 프로세스 검증을 Docker 실적으로 기재하지 않는다.

## 1단계 기록 · 2026-12-15

- [원격 저장소](https://github.com/LeeSeonho235/secure-autofix-pipeline)의 main `488816d8722c77e5203cd0c788e3dd15e3400259`에서 시작했다. 로컬 브랜치는 `feat/kvalue-v3-external-benchmark`다. 사전 등록 `5d87d83`, 데이터·검증 코드·결과 `622af14`에 이어 보고서를 커밋했다. push, PR 생성·병합, Actions 실행, 유료 API 호출은 하지 않았다.
- 7개 저장소에서 부모와 수정본이 한 커밋 차이인 후보 25건을 확인했다. 사전 등록한 7건은 모두 선정했고 5건은 보류, 13건은 제외했다. 4개 프로젝트의 이메일 5건과 카드 2건이다. 공개 코드의 관련 경로만 발췌했으며 테스트 14개는 상위 테스트를 옮겼고 9개는 팀이 작성했다.
- 수정 전 9개 실패·14개 통과, 정답 패치 후 23개 통과. 원인 입력 9개 전부 탐지. 정답 29개 위치 중 누락 0, RFC 절 번호 IP 오탐 1. C0/C2/C2v/C6에서 각 7개 모두 fixed 및 structured. **모델 복구율은 미측정이다.**
- 네트워크 제한 Windows 환경에서 검토한 파일을 임시 폴더로 복사한 뒤 격리 모드 Python 프로세스로 실행했다. Docker 미검증. 신규 17개와 관련 기존 111개 테스트 통과. 실제 결과는 [보고서](kvalue_v3_report.md)에 있다.

## 1단계 파일 지도

| 경로 | 내용 |
|---|---|
| [README](../benchmarks/repair/kvalue_v3/README.md), [SPEC](../benchmarks/repair/kvalue_v3/SPEC.md) | 재현 절차, 발췌 경계, 중복 계열, 고지 |
| [sources.json](../benchmarks/repair/kvalue_v3/sources.json) | 전체 후보, 커밋·라이선스·고정 해시, 선택·제외 근거, 테스트별 출처와 정답 입력 |
| [manifest.json](../benchmarks/repair/kvalue_v3/manifest.json) | 실행할 7개 경로와 생성 파일 SHA-256 |
| `benchmarks/repair/kvalue_v3/<bug_id>/` | 각 subject.py, tests/test_cases.py, LICENSE. 카드 브랜드에 LICENSE.luhn, 이메일 로컬부에 LICENSE.django 추가 |
| [정답 폴더](../benchmarks/repair/kvalue_v3/_oracle/) | 사례별 <code>bug_id.py</code> 7개, 작업 폴더 밖에 유지 |
| [생성기](../scripts/build_kvalue_v3.py), [검증기](../scripts/validate_kvalue_v3.py), [테스트](../tests/test_kvalue_v3.py) | 재생성, 정확한 탐지·전후 JUnit과 조건별 oracle, 무결성 회귀 검사 |
| [사전 등록](prereg/2026-12-15-kvalue-v3.md), [점검 결과](prereg/results/2026-12-15-kvalue-v3/oracle.json) | RQ1~4 규칙과 원문을 뺀 조건별 기록 |
| [작업 보고서](kvalue_v3_report.md), 이 문서 | 후보 전체 표, 결과, 비용 가정, 다음 단계 |

## 다음 채팅에서 시작할 작업

1. `git status -sb`와 `git log -6 --oneline`으로 브랜치와 문서 커밋을 확인한다. 검증한 코드 SHA는 `0fec7983668fb57fdb25151e78e0e5924c83fc2c`다. 신규 작성자·커미터 주소는 공개용 noreply를 유지한다. 1~5단계 전체를 반복하지 않는다.
2. [5단계 보고서](kvalue_v3_phase5_report.md) 순서로 설치 승인과 지출 승인을 구별한다. 영속 Linux 호스트에서 승인 전에는 dry-run·합성 점검만 한다. DB나 보조 파일이 사라져도 신규 시작으로 대체하지 않는다. OneDrive에 장부를 두지 않는다. `eval.yml`은 사용하지 않는다.
3. [데이터 계약](kvalue_v3/README.md)에 따라 `summary.json`의 `research.complete`와 `research.reasons`를 확인한다. `missing=0`만으로 완료를 선언하지 않는다. 실험 단위는 버그 7개다.
4. 원본 대조가 필요한 경우에만 `python scripts/build_kvalue_v3.py --check`를 사용한다. 이 PC의 `../kvalue_v3_research/research-email`에 오프라인 원본 캐시가 있다. `--source`로 지정할 수 있다. 조사 폴더는 커밋에 포함하지 않았다.

오탐 1건, C2v에서 괄호형 토큰이 남은 2개 사례, C6의 구조 공개를 유지해 보고한다. 마스킹 대상에 맞춘 표본이라는 한계와 모델의 공개 코드 암기 가능성도 함께 전달한다.
