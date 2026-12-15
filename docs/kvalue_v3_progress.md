# kvalue_v3 인수인계 · 2026-12-16 KST

## 현재 상태 · 2단계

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

1. `git status -sb`와 `git log -6 --oneline`으로 브랜치와 2단계 보고서 커밋을 확인한다. 원래의 7건 선정, 23개 공개 검사, Windows oracle 검증은 완료됐다.
2. 다음 검증은 [Linux Docker 명령](kvalue_v3/README.md)을 따른다. 공개 oracle 28건, 별도 검사 35개와 대조 패치 7개, 실제 이미지 ID·집계 artifact를 확인한다. 기존 Windows 원자료와 분리해 저장한다. 절차가 검증될 때까지 모델 실험을 보류한다.
3. 재생성이 필요하면 `python scripts/build_kvalue_v3.py --check`로 고정된 GitHub 원본과 대조한다. 이 PC에서만 저장소 옆 `../kvalue_v3_research/research-email`에 7건 모두의 오프라인 원본 캐시가 있다. `--source`로 지정할 수 있다. 조사 폴더는 커밋에 포함하지 않았다.
4. 현 CLI는 오프라인 전용이다. 유료 실험은 이번 범위 밖이다. 별도 승인과 예산 상한, 단가, 제공사·모델·이미지·코드 버전 고정 후에만 전용 `runner.evaluate`와 `plan.resume`을 실모델 진입점에 연결한다. 원문 응답을 보관하는 기존 평가기와 실제 모델을 호출할 수 있는 `eval.yml`을 실행하지 않는다. 불확실한 체크포인트는 자동 재전송하지 않는다.
5. 시각화 시 [계약](kvalue_v3/README.md)의 실행 키와 `manifest.bugs[].path`, `sources.candidates[].bug_id`를 연결한다. synthetic·dry-run·oracle과 모델 자료를 섞지 않는다. 첫 시도와 최종 성공, Hidden 미실행·인프라 오류·실패를 구분한다. 아직 프론트엔드는 없다.

오탐 1건, C2v에서 괄호형 토큰이 남은 2개 사례, C6의 구조 공개를 유지해 보고한다. 마스킹 대상에 맞춘 표본이라는 한계와 모델의 공개 코드 암기 가능성도 함께 전달한다.
