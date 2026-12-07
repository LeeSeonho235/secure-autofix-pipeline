import pytest
from fastapi.testclient import TestClient

from secure_autofix.llm import ScriptedLLM
from secure_autofix.masking import Masker, TokenVault
from secure_autofix.proxy import SecureGateway
from secure_autofix.proxy.app import create_app

SECRET = "sk-proj-abcDEF1234567890abcdefXYZ"
PROMPT = f"담당자: 홍길동 (010-1234-5678) 의 키 {SECRET} 로 실패함"


def echo_llm():
    # 받은 user 메시지를 그대로 되돌려주는 LLM → 복원 검증용
    return ScriptedLLM(lambda msgs: "echo: " + msgs[-1]["content"])


def test_gateway_masks_outbound_and_restores_inbound():
    llm = echo_llm()
    res = SecureGateway(llm).chat([{"role": "user", "content": PROMPT}])
    outbound = llm.all_outbound_text()
    for raw in ("홍길동", "010-1234-5678", SECRET):
        assert raw not in outbound
    assert "[API_KEY_1]" in outbound
    assert res.text == "echo: " + PROMPT
    assert res.entity_counts == {"NAME": 1, "PHONE": 1, "API_KEY": 1}


def test_gateway_audit_log_has_no_raw_values(tmp_path):
    log = tmp_path / "audit.jsonl"
    SecureGateway(echo_llm(), audit_log=log).chat([{"role": "user", "content": PROMPT}])
    content = log.read_text(encoding="utf-8")
    assert SECRET not in content and "홍길동" not in content
    assert "API_KEY" in content


class _BrokenDetector:
    """vault 에는 등록하지만 텍스트는 그대로 두는 잘못된 탐지기 → 누락 차단 동작 확인."""
    name = "broken"

    def detect(self, text):
        return []


def test_gateway_blocks_when_raw_value_leaks():
    vault = TokenVault()
    vault.tokenize("SECRET", "topsecretvalue")
    gw = SecureGateway(echo_llm(), Masker(detectors=[_BrokenDetector()]))
    with pytest.raises(PermissionError):
        gw.chat([{"role": "user", "content": "leak topsecretvalue"}], vault=vault)


def test_proxy_http_roundtrip_and_session():
    llm = echo_llm()
    client = TestClient(create_app(llm=llm, masker=Masker()))
    body = {"model": "x", "messages": [{"role": "user", "content": "메일 a@b.com"}]}
    r1 = client.post("/v1/chat/completions", json=body, headers={"X-Session-Id": "s1"})
    assert r1.status_code == 200
    assert r1.json()["choices"][0]["message"]["content"] == "echo: 메일 a@b.com"
    body2 = {"messages": [{"role": "user", "content": "다른 c@d.com 과 a@b.com"}]}
    client.post("/v1/chat/completions", json=body2, headers={"X-Session-Id": "s1"})
    # 같은 세션에서는 a@b.com 이 계속 [EMAIL_1]
    assert llm.calls[1][-1]["content"] == "다른 [EMAIL_2] 과 [EMAIL_1]"


def test_proxy_mask_preview_and_stream_rejected():
    client = TestClient(create_app(llm=echo_llm()))
    r = client.post("/v1/mask", json={"text": "010-1111-2222"})
    assert r.json()["masked"] == "[PHONE_1]"
    r = client.post("/v1/chat/completions", json={"stream": True, "messages": []})
    assert r.status_code == 400
