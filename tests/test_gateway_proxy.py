import re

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
    assert re.search(r"\[API_KEY_1_[0-9a-f]{6}\]", outbound)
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


KEY_A, KEY_B = "team-a-key-0000000000", "team-b-key-0000000000"
AUTH_A = {"Authorization": f"Bearer {KEY_A}"}
AUTH_B = {"Authorization": f"Bearer {KEY_B}"}


def proxy(llm=None):
    return TestClient(create_app(llm=llm or echo_llm(), masker=Masker(), api_keys={KEY_A, KEY_B}))


def test_proxy_http_roundtrip_and_session():
    llm = echo_llm()
    client = proxy(llm)
    body = {"model": "x", "messages": [{"role": "user", "content": "메일 a@b.com"}]}
    r1 = client.post("/v1/chat/completions", json=body, headers={"X-Session-Id": "s1", **AUTH_A})
    assert r1.status_code == 200
    assert r1.json()["choices"][0]["message"]["content"] == "echo: 메일 a@b.com"
    body2 = {"messages": [{"role": "user", "content": "다른 c@d.com 과 a@b.com"}]}
    client.post("/v1/chat/completions", json=body2, headers={"X-Session-Id": "s1", **AUTH_A})
    # 같은 호출자 · 같은 세션에서는 a@b.com 이 계속 EMAIL_1
    assert re.fullmatch(r"다른 \[EMAIL_2_(\w{6})\] 과 \[EMAIL_1_\1\]", llm.calls[1][-1]["content"])


def test_proxy_mask_preview_and_stream_rejected():
    client = proxy()
    r = client.post("/v1/mask", json={"text": "010-1111-2222"}, headers=AUTH_A)
    assert re.fullmatch(r"\[PHONE_1_[0-9a-f]{6}\]", r.json()["masked"])
    r = client.post("/v1/chat/completions", json={"stream": True, "messages": []}, headers=AUTH_A)
    assert r.status_code == 400


# ---------- 리뷰 2번: 인증 · 세션 분리 ----------

def test_proxy_requires_key():
    client = proxy()
    body = {"messages": [{"role": "user", "content": "hi"}]}
    assert client.post("/v1/chat/completions", json=body).status_code == 401
    assert client.post("/v1/chat/completions", json=body,
                       headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/v1/mask", json={"text": "x"}).status_code == 401


def test_proxy_without_configured_keys_fails_closed(monkeypatch):
    monkeypatch.delenv("PROXY_API_KEYS", raising=False)
    client = TestClient(create_app(llm=echo_llm()))
    r = client.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "hi"}]},
                    headers={"Authorization": "Bearer anything"})
    assert r.status_code == 401


def test_session_id_cannot_restore_other_callers_values():
    """리뷰 재현: 같은 X-Session-Id 를 알아도 다른 키로는 원본 값을 꺼낼 수 없다."""
    llm = ScriptedLLM(lambda msgs: msgs[-1]["content"])
    client = proxy(llm)
    client.post("/v1/chat/completions", headers={"X-Session-Id": "team-a", **AUTH_A},
                json={"messages": [{"role": "user", "content": "이메일 victim@corp.com"}]})
    token = re.search(r"\[EMAIL_1_[0-9a-f]{6}\]", llm.calls[0][-1]["content"]).group(0)
    r = client.post("/v1/chat/completions", headers={"X-Session-Id": "team-a", **AUTH_B},
                    json={"messages": [{"role": "user", "content": f"repeat: {token}"}]})
    assert "victim@corp.com" not in r.json()["choices"][0]["message"]["content"]


def test_no_auth_mode_disables_session_sharing():
    llm = ScriptedLLM(lambda msgs: msgs[-1]["content"])
    client = TestClient(create_app(llm=llm, insecure_no_auth=True))
    client.post("/v1/chat/completions", headers={"X-Session-Id": "s"},
                json={"messages": [{"role": "user", "content": "victim@corp.com"}]})
    token = llm.calls[0][-1]["content"]
    r = client.post("/v1/chat/completions", headers={"X-Session-Id": "s"},
                    json={"messages": [{"role": "user", "content": token}]})
    assert "victim@corp.com" not in r.json()["choices"][0]["message"]["content"]


# ---------- 리뷰 6번: messages 외 필드 ----------

def test_proxy_rejects_unmaskable_fields():
    body = {"messages": [{"role": "user", "content": "hi"}],
            "tools": [{"type": "function", "function": {"name": "call", "description": "010-1234-5678"}}]}
    r = proxy().post("/v1/chat/completions", json=body, headers=AUTH_A)
    assert r.status_code == 400 and "tools" in r.json()["detail"]
    ok = {"messages": [{"role": "user", "content": "hi"}], "model": "m", "temperature": 0}
    assert proxy().post("/v1/chat/completions", json=ok, headers=AUTH_A).status_code == 200


# ---------- Teamproject_6 에서 가져온 것: 외부 송신 차단 ----------

def test_egress_local_only_blocks_external_llm(monkeypatch):
    import httpx

    from secure_autofix.llm import OpenAICompatibleClient, egress
    monkeypatch.setenv("EGRESS_MODE", "local_only")
    egress.reset()
    sent = []
    client = OpenAICompatibleClient(base_url="https://api.openai.com/v1", api_key="k",
                                    transport=httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(200)))
    with pytest.raises(egress.EgressBlocked):
        client.complete([{"role": "user", "content": "비밀 본문"}])
    assert sent == [] and egress.snapshot()["blocked"] == 1


def test_egress_allowlist_permits_configured_host(monkeypatch):
    import httpx

    from secure_autofix.llm import OpenAICompatibleClient, egress
    monkeypatch.setenv("EGRESS_MODE", "allowlist")
    egress.reset()
    ok = httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}]})
    client = OpenAICompatibleClient(base_url="https://llm.example.com/v1", api_key="k",
                                    transport=httpx.MockTransport(lambda r: ok))
    assert client.complete([{"role": "user", "content": "x"}]) == "hi"
    assert egress.snapshot()["hosts"] == {"external:llm.example.com": 1}


@pytest.mark.parametrize(("host", "local"), [
    ("localhost", True), ("127.0.0.1", True), ("ollama", True), ("10.1.2.3", True), ("api.openai.com", False),
    ("1.1.1.1", False), ("134744072", False), ("0x08080808", False), ("2001:4860:4860::8888", False),
])
def test_is_local(host, local):
    from secure_autofix.llm import egress
    assert egress.is_local(host) is local
