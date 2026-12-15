# kvalue_v3 실모델 실행 조건 추가 등록

2026-12-16 KST · 기준 `f34aae646207a66746fc45731343f3ee48f54153`. v3 모델 응답을 관측하기 전에 결정했다. 이 문서와 합성 시험의 1달러는 지출 승인을 뜻하지 않는다.

[원 계획](2026-12-15-kvalue-v3.md), [Hidden](2026-12-15-kvalue-v3-hidden.md), [장애와 분모](2026-12-16-kvalue-v3-infra.md)를 따른다. 승인된 가상 데이터 7개만 manifest 순으로 사용한다. 반복마다 시작 조건을 한 칸씩 옮겨 C0·C2·C2v·C6를 각각 3회, 세션당 최대 3시도로 진행한다. 프롬프트, 마스킹, 패치 정책, 공개 검사와 최종 별도 채점, 대역 검사 비활성화, 7·4·6건 분석 및 확증 보류 규칙을 유지한다. Hidden 결과로 패치를 고르거나 재시도하지 않는다.

## 요청 조건

- [팀 실험 49504196198](https://github.com/LeeSeonho235/secure-autofix-pipeline/actions/runs/49504196198/job/152402086890)에서 OpenRouter, `anthropic/claude-haiku-5.5`, 빈 `extra_body`, 실제 제공사 Claude Platform on AWS를 확인했다. [기존 설정](2026-12-15-misconception.md)과 같이 temperature 0.1, 추론 기본값과 HTTP 제한 120초를 사용한다. Docker 제한도 120초다.
- 이번에는 [제공사](https://openrouter.ai/provider/claude-on-aws)를 명시한다. [라우팅 규격](https://openrouter.ai/docs/guides/routing/provider-selection)에 따라 `provider.only`와 `order` 모두 `["claude-on-aws"]`, `allow_fallbacks=false`, `max_price={"prompt":0.1,"completion":0.5,"request":0}`로 고정한다. 모델·제공사 응답이 다르거나 누락되면 수리를 중단한다. 사용자 환경의 임의 본문 설정, 자동 재전송, 리디렉션, 스트리밍은 허용하지 않는다.
- [모델 가격과 매개변수](https://openrouter.ai/anthropic/claude-haiku-5.5) 기준 백만 토큰당 입력 0.10달러, 출력 0.50달러다. 출력에 추론을 포함해 `max_tokens=8192`를 새로 적용한다. 긴 답변 절단이 결과에 영향을 줄 수 있다. 입력은 최종 messages의 공백 없는 UTF-8 JSON 바이트 수에 형식 여유 1,024를 더해 32,768 초과 시 전송하지 않는다. 원격 토크나이저의 정확한 계수는 불가능하므로 추정치를 사용량으로 기록하지 않는다. 실제 입력·출력 초과가 관측돼도 중단한다.
- 매 요청 전 제한 전체 가격 0.0073728달러를 선점한다. 252건의 제한 합은 1.8579456달러다. 별도의 승인액과 전용 키 한도를 적용한다. 캐시·수수료·공급자 변경 등에 따라 외부 청구액은 달라질 수 있다. [usage](https://openrouter.ai/docs/cookbook/administration/usage-accounting)의 cost를 별도 기록하고 실제 지출 장부에는 10⁻⁹달러로 올림한다. 사용량 기반 추정은 기존 공식 그대로이며 추론을 더하지 않는다.

## 중단과 재개

실험 ID는 `v3-model-v1`로 고정한다. 최초 요청 전에 커밋·이미지 ID·고정 베이스·계획·설정·승인 예산을 기록한다. 중복 실행과 과금 불명 요청의 자동 재전송을 금지한다. 불확실한 경우 전체를 중단하고 제공사 내역 확인 후에만 해당 슬롯을 제외하고 계속할 수 있다. 과금 불명 비용은 보수적으로 선점액을 유지한다. 결과 저장 중단으로 잃은 슬롯은 누락으로 보고한다.

비어 있지 않은 유효한 응답의 cost만 없으면 정상 수신과 과금 불확실을 각각 1회 기록하고 해당 수리는 인프라 오류로 종료한다. 사용량이 빠지고 cost가 확인되면 토큰 및 해당 추정만 미측정으로 둔다. 전송 전 한도 차단은 요청 수에 넣지 않는다. 실험 전체에 이 규칙을 적용하고 유리한 결과만 재실행하지 않는다. 합성·Docker 대조 사례는 모두 `synthetic=true`로 분리한다.
