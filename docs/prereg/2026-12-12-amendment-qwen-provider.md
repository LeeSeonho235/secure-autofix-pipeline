# 사전 등록 보충: Qwen 제공사 고정 (2026-12-12)

> 원래 문서: [2026-12-12-xmodel-ablation.md](2026-12-12-xmodel-ablation.md). **Qwen 본 실행 전에** 커밋한다.

## 무엇이 있었나
- 원래 규칙: "연결 확인에서 OpenRouter가 실제로 연결한 제공사로 고정한다."
- Qwen 연결 확인(run 48960781963)에서는 한 실행 안에서도 제공사가 바뀌었다: C0 = Modal, Tenstorrent / C2 = Reka, Tenstorrent / C5 = Reka. 제공사가 여러 개일 때의 규칙이 없었다.

## 정하는 규칙 (기계적으로)
1. 연결 확인의 세 조건에서 **나온 조건 수가 가장 많은** 제공사를 고른다: Reka 2, Tenstorrent 2, Modal 1.
2. 동률이면 **이름의 알파벳 순서가 앞선** 제공사를 고른다 → **Reka**.
3. 본 실행 `extra_body`: `{"provider": {"order": ["Reka"], "allow_fallbacks": false}, "reasoning": {"enabled": false}}`
4. Reka로 요청이 실패해 LLM 오류가 생기면 그대로 보고한다. 다른 제공사로 바꾸지 않는다. 결과의 `providers`가 Reka 하나인지 확인해 보고한다.

연결 확인 결과는 원래 문서대로 본 결과에 넣지 않는다.
