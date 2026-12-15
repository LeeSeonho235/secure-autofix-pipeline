# 관련 연구와 도구 비교

> 확인 시점: 2026년 12월. 논문은 버전과 표 번호까지 적는다. 원문을 직접 읽지 못한 것은 "간접 확인"으로 표시한다.

## 한눈에 보기

| | 마스킹 방식 | 되돌리기 | 한국 개인정보 | 코드 수리 연결 | 값이 원인인 버그 측정 | 비고 |
|---|---|---|---|---|---|---|
| **이 프로젝트** | 규칙 + 문맥 + 검증식, 토큰 `[ENTITY_N_tag]` + **구조 정보 범례** | O (세션 대응표) | 주민·외국인등록번호, 사업자번호, 휴대폰·유선, 계좌, 여권 | O (샌드박스 검증 · PR) | **O (kvalue v1·v2·v2b)** | 범례 유효성 정보가 틀리면 해롭다는 실패 사례도 보고 |
| Polaris-Mist (arXiv:2612.00074**v3**, 심사 전) | 작은 LLM 태거(1B/8B), HMAC 토큰 `[KIND_<12hex>]` | O | 한국어 평가 없음, 토큰 분리 규칙에 한글 전용 범위 없음 | O (Codex CLI 앞 게이트웨이) | X (SWE-bench는 공개 코드) | SWE-bench 50문제 90% vs 88% (Table VII). 외부 도구로 나가는 값 차단 |
| Preempt (NDSS 2026) — **간접 확인** | 형식 보존 암호화(FPE) + mDP | 본문은 "정확한 복원 포기", 표(S7)는 "FPE" | 확인 못 함 | 확인 못 함 (QA 평가) | X | Polaris-Mist Table S7을 통해서만 확인 |
| Microsoft Presidio | 인식기(정규식 · NER) + 익명화 | 위치 정보가 있어야 복원 | 주민·외국인등록번호, 사업자번호, 여권, 운전면허 인식기 있음 | X (라이브러리) | X | API 키 · 시크릿 인식기 없음 |
| LiteLLM 가드레일 | Presidio 연동, 토큰 `<PERSON_1>` | O (출력 복원, 스트리밍 포함) | Presidio에 따름 | X (프록시) | X | 가드레일 훅 다수 |
| LLM Guard (Protect AI) — 저장소 보관(archived) | Anonymize / Vault / Deanonymize, `[REDACTED_PERSON_1]` | O (유사 일치 복원) | 영어 · 중국어 위주 | X | X | `use_faker`로 가짜 값 치환 옵션 |
| OpenHands | 내장 개인정보 마스킹 없음 | – | – | O (에이전트) | X | 외부 프록시 연동 문서 |
| GitHub Copilot Autofix | 마스킹 대신 약관으로 데이터 보호 | – | – | O (CodeQL 경고 대상) | X | CodeQL로 검증, best-effort |
| LLM-Redactor (arXiv:2604.12064, 2026-04, 심사 전) | 8가지 기법 비교(로컬 추론, 플레이스홀더 복원식 가리기, 바꿔 쓰기, 차분 프라이버시 잡음 등) | O (가리기 방식) | 확인 못 함 | 코딩 에이전트 요청 보호를 다룸 | X | 요약만 확인 |
| Privacy Oracle (CCS 2008) · Agrigento (NDSS 2017) | 마스킹 아님: **입력을 바꿔 출력 차이로 유출 찾기**(차분 분석) | – | – | X (앱 · 네트워크 트래픽) | X | 우리 대역 검사의 원리. 인코딩 · 난독화된 유출, 실행마다 달라지는 값 처리 |

## 우리 프로젝트만의 지점 (조합으로 주장)
1. **값이 원인인 버그에서 마스킹의 비용을 측정했다.** 선행 연구는 일반 코드(Polaris-Mist)나 QA(Preempt)에서 쟀다.
2. **개인정보가 아닌 구조 정보 범례**로 그 비용을 줄였다. 형식 보존 치환(Preempt)과 달리 밖으로 보내는 가짜 값이 없어 실존 번호 문제가 없다(대역 검사의 대역 값은 샌드박스 안에서만 쓴다).
3. **범례가 틀리면 해롭다는 실패 사례**를 원인까지 보고했다. 외국인등록번호 검증식이 자료마다 달라 모델이 없는 규칙을 지어냈다(evaluation.md 4장).
4. 한국 개인정보 형식(주민·외국인등록번호, 사업자번호 검증 자리)을 탐지 · 범례 · 버그셋 모두에서 다룬다.
5. 샌드박스 검증, 테스트 조작 방지(카나리, 테스트별 비교), 토큰 분리 실행, 원래 값 하드코딩 거부.
6. **대역 검사**: 차분 분석(Privacy Oracle, Agrigento)을 LLM 수리 프롬프트의 실패 로그에 적용하고, 범례를 공개 범위로 삼고, 같은 실패를 재현하는 대역만 비교했다. 원리는 새롭지 않고 적용 · 조합이 우리 쪽 지점이다(evaluation.md 7장).

## 우리 프로젝트에 없는 것 (정직하게)
- Polaris-Mist의 학습된 탐지기, 유니코드 위장 방어 평가, 외부 도구로 나가는 값 차단.
- Presidio 수준의 다국어 인식기 범위.
- 큰 규모 실험: 지금은 세 회사 4개 모델(Claude Haiku · Sonnet 5.5, Gemini 3.5 Flash-Lite, Qwen 3.8 27B), 버그 24개 이하의 파일럿이다.

## 출처
- Polaris-Mist: Liu et al., "Polaris-Mist: Fast Reversible Privacy Gateways for Enterprise Cloud LLM and Agent Workflows", arXiv:2612.00074v3 (2026-12-10), RightWay AI Research
- Preempt: Polaris-Mist v3의 참고문헌 [9]과 Table S7 (원문 미확인)
- Presidio: https://github.com/microsoft/presidio
- LiteLLM: https://github.com/BerriAI/litellm
- LLM Guard: https://github.com/protectai/llm-guard
- OpenHands: https://github.com/All-Hands-AI/OpenHands
- GitHub Copilot Autofix: https://docs.github.com/en/code-security/code-scanning/managing-code-scanning-alerts/responsible-use-autofix-code-scanning
- python-stdnum (버그셋 v2 원본): https://pypi.org/project/python-stdnum/2.2/
- LLM-Redactor: Owusu Agyemang et al., arXiv:2604.12064 (2026-04-13), https://arxiv.org/abs/2604.12064 (초록 · 요약만 확인)
- Privacy Oracle: Jung et al., "Privacy Oracle: a system for finding application leaks with black box differential testing", CCS 2008, pp. 279-288
- Agrigento: Continella et al., "Obfuscation-Resilient Privacy Leak Detection for Mobile Apps Through Differential Analysis", NDSS 2017, https://www.ndss-symposium.org/ndss2017/ndss-2017-programme/obfuscation-resilient-privacy-leak-detection-mobile-apps-through-differential-analysis/
