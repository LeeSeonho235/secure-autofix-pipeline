# kvalue_v3 인수인계 · 2026-12-15

## 현재 상태

- [원격 저장소](https://github.com/LeeSeonho235/secure-autofix-pipeline)의 main `488816d8722c77e5203cd0c788e3dd15e3400259`에서 시작했다. 로컬 브랜치는 `feat/kvalue-v3-external-benchmark`다. 사전 등록 `5d87d83`, 데이터·검증 코드·결과 `622af14`에 이어 보고서를 커밋했다. push, PR 생성·병합, Actions 실행, 유료 API 호출은 하지 않았다.
- 7개 저장소에서 부모와 수정본이 한 커밋 차이인 후보 25건을 확인했다. 사전 등록한 7건은 모두 선정했고 5건은 보류, 13건은 제외했다. 4개 프로젝트의 이메일 5건과 카드 2건이다. 공개 코드의 관련 경로만 발췌했으며 테스트 14개는 상위 테스트를 옮겼고 9개는 팀이 작성했다.
- 수정 전 9개 실패·14개 통과, 정답 패치 후 23개 통과. 원인 입력 9개 전부 탐지. 정답 29개 위치 중 누락 0, RFC 절 번호 IP 오탐 1. C0/C2/C2v/C6에서 각 7개 모두 fixed 및 structured. **모델 복구율은 미측정이다.**
- 네트워크 제한 Windows 환경에서 검토한 파일을 임시 폴더로 복사한 뒤 격리 모드 Python 프로세스로 실행했다. Docker 미검증. 신규 17개와 관련 기존 111개 테스트 통과. 실제 결과는 [보고서](kvalue_v3_report.md)에 있다.

## 파일 지도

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

1. `git status -sb`와 `git log -3 --oneline`으로 로컬 커밋을 확인한다. 팀원의 PR이나 main에 변경을 적용하지 않는다. 이 단계까지 기존 파일의 수정은 없다.
2. 검증을 이어갈 첫 대상은 Linux Docker다. [README의 이미지 빌드 및 검증 명령](../benchmarks/repair/kvalue_v3/README.md)을 사용한다. 기존 Windows 원자료를 덮어쓰지 말고 별도 출력에 보관한다. 같은 환경에서 끝난 프로세스 검사는 관련 코드가 바뀔 때만 다시 한다.
3. 재생성이 필요하면 `python scripts/build_kvalue_v3.py --check`로 고정된 GitHub 원본과 대조한다. 이 PC에서만 저장소 옆 `../kvalue_v3_research/research-email`에 7건 모두의 오프라인 원본 캐시가 있다. `--source`로 지정할 수 있다. 조사 폴더는 커밋에 포함하지 않았다.
4. 실제 모델을 사용하기 전에 전송 직전의 노출 계측, 비용 한도와 제공사 설정, 첫 시도 지표 추출을 점검한다. 현재 `eval.yml`은 실행하면 실제 호출로 연결된다. 이 작업에서 유료 실행은 승인되지 않았다. 첫 시도 성공은 structured인 fixed 행 중 attempts가 1인 경우로 계산한다. 같은 버그의 3회 반복은 한 관측 단위로 묶는다.
5. 시각화 시 `manifest.bugs[].path`와 `sources.candidates[].bug_id`가 연결 키다. 기존 평가기의 runs[].bug는 앞에 `kvalue_v3/`가 붙는다. `oracle.json`은 `kind=oracle`이고 조건별 before/after 키가 JUnit ID다. 실제 모델 자료와 섞지 않는다.

오탐 1건, C2v에서 괄호형 토큰이 남은 2개 사례, C6의 구조 공개를 유지해 보고한다. 마스킹 대상에 맞춘 표본이라는 한계와 모델의 공개 코드 암기 가능성도 함께 전달한다.
