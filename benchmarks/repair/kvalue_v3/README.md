# kvalue_v3 · 외부 자연 버그 파일럿

공개 Python 프로젝트 4개에서 수정된 **서로 다른 버그 7건**을 발췌했다. 이메일 5건과 테스트 카드 2건이다. 23개 검사 중 수정 전 9개가 실패하고 14개가 통과했다. 고정한 정답 패치를 적용하면 같은 23개가 모두 통과했다. Windows의 네트워크가 차단된 작업 환경에서 확인했다. Docker와 실제 모델 성능은 미확인이다.

- [출처와 전체 후보 25건](sources.json) · [사례별 구성](SPEC.md) · [실행 목록](manifest.json)
- [사전 등록](../../../docs/prereg/2026-12-15-kvalue-v3.md) · [작업 보고서](../../../docs/kvalue_v3_report.md) · [oracle 원자료](../../../docs/prereg/results/2026-12-15-kvalue-v3/oracle.json)

## 실행 방법

저장소 루트에서 Python 3.12 가상환경을 사용한다. 기본 검사는 외부 프로젝트를 불러오거나 실행하지 않는다.

```sh
python -m pip install -e ".[dev]"
python scripts/validate_kvalue_v3.py
python -m pytest tests/test_kvalue_v3.py
```

고정된 원본과 비교하려면 다음 중 한 가지를 사용한다. 첫 명령은 공개 GitHub에서 원본을 읽고 두 번째는 오프라인 캐시를 쓴다. 캐시는 `<전체 SHA>/<저장소 내부 경로>`에 원본 바이트를 보관한다. 커밋·경로·원본 SHA-256은 sources.json에 있다. `--check`를 빼면 생성 파일을 쓴다. 새로 만들 때는 `--out eval_out/rebuilt`로 별도 폴더를 지정할 수 있다. README, SPEC, sources와 과거 결과는 생성 대상에서 제외한다.

```sh
python scripts/build_kvalue_v3.py --check
python scripts/build_kvalue_v3.py --source /path/to/cache --check
```

## 정답 패치 점검

외부 코드를 검토한 뒤 격리해서 실행한다. 권장 경로는 Docker가 있는 Linux 환경이다. 테스트 버전은 이번 측정에 맞췄다.

```sh
docker build -f docker/sandbox.Dockerfile --build-arg "REQUIREMENTS=pytest==9.2.0 pytest-timeout==2.4.0" -t secure-autofix-sandbox:py312 .
python scripts/validate_kvalue_v3.py --oracle --out eval_out/v3-docker.json
```

Docker가 없고 **이미 네트워크와 작업 권한을 제한한 환경**에서만 다음 명령을 사용한다. `process`는 임시 폴더와 Python 격리 모드, 최소 환경 변수로 실행한다. 자체적인 운영체제 격리나 네트워크 차단은 제공하지 않는다. 이번 기록은 이 경로에서 나왔다.

```sh
python scripts/validate_kvalue_v3.py --oracle --runner process --out eval_out/v3-oracle.json
```

검증기는 네 조건에 대해 기존 평가기의 정답 응답, 계측 게이트웨이, RepairAgent, 카나리와 JUnit 비교를 사용한다. 실행 시점의 버그 코드와 고정본의 검사 ID·결과를 따로 확인한다. 한 조건만 기존 CLI로 보려면 아래처럼 실행한다. `--llm oracle`을 유지한다. 이 옵션이 없는 기존 평가기의 기본값은 실제 모델이다.

```sh
python scripts/eval_repair.py --manifest benchmarks/repair/kvalue_v3/manifest.json --llm oracle --sandbox docker --mask-mode legend_shape --k 1 --max-attempts 1 --timeout 120 --out eval_out/v3-c6
```

다른 조건에는 `none`, `token`, `token_var`를 각각 쓴다. 기존 CLI는 실행 결과가 실패여도 프로세스가 정상 종료될 수 있다. results.json의 각 행에서 fixed와 structured를 확인한다. oracle은 정답을 넣는 절차다. 여기서 얻은 성공 횟수와 토큰 수를 모델 성능이나 과금 자료에 합치지 않는다.

## 배포 시 유의사항

각 사례의 `LICENSE*`는 해당 폴더의 원본 발췌, 변환한 테스트와 짝이 되는 `_oracle/<bug_id>.py`에도 적용된다. 파일을 별도로 배포할 때 관련 고지를 함께 제공한다. 상세 출처와 어댑터 범위는 [SPEC](SPEC.md)에 있다. 테스트는 가상 값만 사용하며 외부 서비스에 접속하지 않는다.
