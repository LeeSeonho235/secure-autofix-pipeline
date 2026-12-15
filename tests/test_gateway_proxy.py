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
    # vault 에 있는 값은 탐지기가 놓쳐도 전파로 가려진다
    assert "topsecretvalue" not in gw.chat([{"role": "user", "content": "leak topsecretvalue"}],
                                           vault=vault).masked_messages[0]["content"]
    # 전파는 더 긴 낱말 속 글자를 건드리지 않는다 → 이중 안전장치가 전송을 막아야 한다
    with pytest.raises(PermissionError):
        gw.chat([{"role": "user", "content": "leak xtopsecretvaluex"}], vault=vault)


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


def test_proxy_mask_preview():
    client = proxy()
    r = client.post("/v1/mask", json={"text": "010-1111-2222"}, headers=AUTH_A)
    assert re.fullmatch(r"\[PHONE_1_[0-9a-f]{6}\]", r.json()["masked"])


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


# ---------- P5: 본문 크기 · 속도 제한 · 스트리밍 ----------

def test_body_size_limit_413():
    client = TestClient(create_app(llm=echo_llm(), api_keys={KEY_A}, max_body_bytes=1000))
    big = {"messages": [{"role": "user", "content": "x" * 5000}]}
    assert client.post("/v1/chat/completions", json=big, headers=AUTH_A).status_code == 413
    small = {"messages": [{"role": "user", "content": "hi"}]}
    assert client.post("/v1/chat/completions", json=small, headers=AUTH_A).status_code == 200


def test_body_size_limit_without_content_length():
    """Content-Length 없이(청크 전송) 보내도 실제 받은 양으로 끊는다."""
    import asyncio

    from secure_autofix.proxy.limits import BodySizeLimitMiddleware
    sent = []

    async def app(scope, receive, send):
        while (await receive()).get("more_body"):
            pass
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    msgs = iter([{"type": "http.request", "body": b"x" * 600, "more_body": True},
                 {"type": "http.request", "body": b"x" * 600, "more_body": False}])

    async def receive():
        return next(msgs)

    async def send(m):
        sent.append(m)

    asyncio.run(BodySizeLimitMiddleware(app, 1000)({"type": "http", "headers": []}, receive, send))
    assert sent[0]["status"] == 413


def test_rate_limit_per_key_429():
    client = TestClient(create_app(llm=echo_llm(), api_keys={KEY_A, KEY_B}, rate_limit_per_minute=3))
    body = {"messages": [{"role": "user", "content": "hi"}]}
    codes = [client.post("/v1/chat/completions", json=body, headers=AUTH_A).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]
    assert client.post("/v1/chat/completions", json=body, headers=AUTH_B).status_code == 200  # 키별로 따로


def test_rate_limiter_refills():
    from secure_autofix.proxy.limits import RateLimiter
    rl = RateLimiter(60)  # 초당 1개
    assert all(rl.allow("k", now=0.0) for _ in range(60)) and not rl.allow("k", now=0.0)
    assert rl.allow("k", now=1.01)


@pytest.mark.parametrize("chunk", [1, 2, 3, 5, 7, 11, 64])
def test_stream_restorer_handles_split_tokens(chunk):
    from secure_autofix.proxy.limits import StreamRestorer
    v = TokenVault()
    t1, t2 = v.tokenize("EMAIL", "kim@corp.com"), v.tokenize("PHONE", "010-1234-5678")
    text = f"연락처 {t1} / {t2}, 배열 a[0] 그리고 [not a token] 끝 ["
    r = StreamRestorer(v)
    out = "".join(r.feed(text[i:i + chunk]) for i in range(0, len(text), chunk)) + r.flush()
    assert out == "연락처 kim@corp.com / 010-1234-5678, 배열 a[0] 그리고 [not a token] 끝 ["


def test_stream_restorer_does_not_buffer_forever():
    from secure_autofix.proxy.limits import StreamRestorer
    r = StreamRestorer(TokenVault(), max_hold=10)
    assert r.feed("[") == ""
    assert r.feed("x" * 20) == "[" + "x" * 20  # 닫히지 않은 채 길어지면 토큰이 아님


def test_proxy_streaming_restores_tokens_across_chunks():
    import json as _json
    llm = ScriptedLLM(lambda msgs: "답: " + msgs[-1]["content"], stream_chunk=3)
    client = proxy(llm)
    body = {"stream": True, "messages": [{"role": "user", "content": "메일 victim@corp.com 확인"}]}
    with client.stream("POST", "/v1/chat/completions", json=body, headers=AUTH_A) as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        lines = [ln for ln in r.iter_lines() if ln.startswith("data: ")]
    assert lines[-1] == "data: [DONE]"
    text = "".join((_json.loads(ln[6:])["choices"][0]["delta"].get("content") or "") for ln in lines[:-1])
    assert text == "답: 메일 victim@corp.com 확인"
    assert "victim@corp.com" not in llm.all_outbound_text()


def test_openai_client_parses_sse():
    import httpx

    from secure_autofix.llm import OpenAICompatibleClient
    sse = ('data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
           'data: {"choices":[{"delta":{"content":"[EMAIL_"}}]}\n\n'
           'data: {"choices":[{"delta":{"content":"1_abcdef] ok"}}]}\n\n'
           "data: [DONE]\n\n")
    client = OpenAICompatibleClient(base_url="http://localhost:9/v1", api_key="k", transport=httpx.MockTransport(
        lambda r: httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})))
    assert list(client.stream([{"role": "user", "content": "x"}])) == ["[EMAIL_", "1_abcdef] ok"]


# ---------- P6: local_only 의 DNS 확인 ----------

@pytest.mark.parametrize(("host", "addrs", "expected"), [
    ("ollama", ["172.18.0.5"], "local"),
    ("llm.internal", ["10.0.0.7", "fd00::7"], "local"),
    ("evil-host.local", ["93.184.216.34"], "blocked"),          # 이름은 로컬 같지만 공인 IP
    ("mixed.internal", ["10.0.0.7", "8.8.8.8"], "blocked"),     # 하나라도 공인 IP 면 차단
    ("ghost", OSError("NXDOMAIN"), "blocked"),                  # 조회 실패 → 차단 (fail-closed)
    ("127.0.0.1", None, "local"),                               # IP 는 조회하지 않음
    ("8.8.8.8", None, "blocked"),
])
def test_egress_classify_resolves_names(host, addrs, expected):
    from secure_autofix.llm import egress
    egress.reset()

    def resolver(h):
        assert addrs is not None, "IP 리터럴은 DNS 조회를 하지 않아야 함"
        if isinstance(addrs, Exception):
            raise addrs
        return addrs

    assert egress.classify(host, frozenset(), resolver) == expected


def test_egress_dns_cache_ttl():
    from secure_autofix.llm import egress
    egress.reset()
    calls = []
    resolver = lambda h: calls.append(h) or ["10.0.0.1"]  # noqa: E731
    assert egress.resolves_local("svc", resolver, now=0.0)
    assert egress.resolves_local("svc", resolver, now=10.0)
    assert len(calls) == 1
    assert egress.resolves_local("svc", resolver, now=100.0) and len(calls) == 2


def test_local_only_blocks_name_resolving_to_public_ip(monkeypatch):
    import httpx

    from secure_autofix.llm import OpenAICompatibleClient, egress
    monkeypatch.setenv("EGRESS_MODE", "local_only")
    egress.reset()
    monkeypatch.setattr(egress, "_resolve", lambda h: ["93.184.216.34"])
    sent = []
    client = OpenAICompatibleClient(base_url="http://ollama:11434/v1", transport=httpx.MockTransport(
        lambda r: sent.append(r) or httpx.Response(200)))
    with pytest.raises(egress.EgressBlocked):
        client.complete([{"role": "user", "content": "x"}])
    assert sent == []


def test_leak_guard_catches_short_korean_name():
    """누출 검사도 3글자 이름을 본다. 조사가 붙은 경우도 포함."""
    v = TokenVault()
    v.tokenize("NAME", "홍길동")  # pii-ok
    gw = SecureGateway(ScriptedLLM(["ok"]))
    for leaked in ["assert owner() == '홍길동'", "홍길동이 주문"]:  # pii-ok
        with pytest.raises(PermissionError):
            gw._assert_no_leak([{"role": "user", "content": leaked}], v)
    gw._assert_no_leak([{"role": "user", "content": "소설 홍길동전"}], v)  # pii-ok  다른 낱말은 막지 않는다
