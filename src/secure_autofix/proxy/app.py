"""OpenAI 호환 HTTP 보안 프록시.

개발자 도구(IDE 플러그인, 스크립트, 에이전트)는 base_url 과 키만 바꾸면 된다.

    export OPENAI_BASE_URL=http://localhost:8080/v1
    export OPENAI_API_KEY=<관리자가 발급한 프록시 키>   # OpenAI SDK 가 Authorization: Bearer 로 보냄

- POST /v1/chat/completions : 요청 마스킹 → 상위 LLM 전달 → 응답 복원
- POST /v1/mask             : 마스킹 결과 미리보기 (디버깅/데모용)
- GET  /healthz             : 상태 + 외부 송신 건수

인증: PROXY_API_KEYS(쉼표 구분)에 있는 키만 허용한다. 키가 하나도 없으면 모든 요청을 거부한다(fail closed).
로컬 개발에서만 PROXY_INSECURE_NO_AUTH=1 로 끌 수 있고, 이때는 세션 공유도 꺼진다.

세션: 헤더 `X-Session-Id` 를 주면 같은 세션의 요청끼리 토큰 매핑을 공유한다.
세션 저장소는 (호출자 키, 세션 ID) 로 나뉘므로, 다른 사람이 세션 ID 를 알아도 내 원본 값을 복원할 수 없다.
"""

from __future__ import annotations

import hashlib
import hmac
import os

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from ..llm import LLMClient, OpenAICompatibleClient, egress
from ..masking import Masker, TokenVault, VaultStore, default_detectors
from .gateway import SecureGateway

# 외부 LLM 으로 그대로 넘겨도 되는(개인정보가 들어갈 수 없는) 필드만 허용한다.
# tools · functions · response_format 등은 자유 텍스트가 들어가므로 마스킹 지원 전까지 거부한다.
ALLOWED_EXTRA = frozenset({"model", "temperature", "top_p", "max_tokens", "max_completion_tokens",
                           "stop", "seed", "presence_penalty", "frequency_penalty", "n"})


class MaskRequest(BaseModel):
    text: str


def _load_keys(api_keys: set[str] | None) -> set[str]:
    if api_keys is not None:
        return set(api_keys)
    return {k.strip() for k in os.getenv("PROXY_API_KEYS", "").split(",") if k.strip()}


def create_app(llm: LLMClient | None = None, masker: Masker | None = None,
               audit_log: str | None = None, api_keys: set[str] | None = None,
               insecure_no_auth: bool | None = None) -> FastAPI:
    llm = llm or OpenAICompatibleClient()
    masker = masker or Masker(default_detectors(use_ner=os.getenv("PROXY_USE_NER") == "1",
                                                ner_model=os.getenv("PROXY_NER_MODEL")))
    gateway = SecureGateway(llm, masker, audit_log or os.getenv("PROXY_AUDIT_LOG"))
    vaults = VaultStore(ttl_seconds=int(os.getenv("PROXY_SESSION_TTL", "3600")))
    keys = _load_keys(api_keys)
    no_auth = (os.getenv("PROXY_INSECURE_NO_AUTH") == "1") if insecure_no_auth is None else insecure_no_auth
    app = FastAPI(title="Secure LLM Proxy", version="0.2.0")

    def caller_id(authorization: str | None) -> str | None:
        """호출자 식별자(키의 해시). 인증 실패 시 401. 인증을 끈 경우 None (세션 공유 안 함)."""
        if no_auth:
            return None
        key = (authorization or "").removeprefix("Bearer ").strip()
        if not key or not any(hmac.compare_digest(key, k) for k in keys):
            raise HTTPException(401, "유효한 프록시 키가 필요합니다 (Authorization: Bearer <키>)")
        return hashlib.sha256(key.encode()).hexdigest()[:16]

    @app.get("/healthz")
    def healthz():
        return {"status": "ok", "auth": "disabled" if no_auth else "required", "egress": egress.snapshot()}

    @app.post("/v1/mask")
    def mask_preview(req: MaskRequest, authorization: str | None = Header(default=None)):
        caller_id(authorization)
        res = masker.mask(req.text, TokenVault())
        return {"masked": res.text, "entities": res.counts}

    @app.post("/v1/chat/completions")
    def chat_completions(body: dict, x_session_id: str | None = Header(default=None),
                         authorization: str | None = Header(default=None)):
        caller = caller_id(authorization)
        if body.get("stream"):
            raise HTTPException(400, "stream=true 는 아직 지원하지 않습니다 (토큰 경계 복원 문제)")
        messages = body.get("messages")
        if not isinstance(messages, list):
            raise HTTPException(400, "messages 필드가 필요합니다")
        unsupported = set(body) - ALLOWED_EXTRA - {"messages", "stream"}
        if unsupported:
            raise HTTPException(400, f"마스킹을 지원하지 않는 필드: {sorted(unsupported)}")

        # 멀티모달(content 가 리스트) 은 텍스트 파트만 남긴다
        norm = []
        for m in messages:
            c = m.get("content")
            if isinstance(c, list):
                c = "\n".join(p.get("text", "") for p in c if p.get("type") == "text")
            norm.append({"role": m.get("role", "user"), "content": c or ""})

        extra = {k: v for k, v in body.items() if k in ALLOWED_EXTRA}
        # 세션 저장소는 호출자별로 분리. 인증이 꺼져 있으면 세션을 공유하지 않는다.
        vault = vaults.get(f"{caller}:{x_session_id}" if caller and x_session_id else None)
        try:
            res = gateway.chat(norm, vault=vault, session_id=x_session_id, **extra)
        except PermissionError as e:
            raise HTTPException(422, str(e)) from e

        return {
            "id": "chatcmpl-secure-proxy",
            "object": "chat.completion",
            "model": extra.get("model", ""),
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": res.text}}],
            "x_masking": {"entities": res.entity_counts, "unknown_tokens": res.unknown_tokens,
                          "leftover_tokens": res.leftover_tokens},
        }

    return app


def run(host: str = "127.0.0.1", port: int = 8080) -> None:  # pragma: no cover
    import uvicorn
    uvicorn.run(create_app(), host=host, port=port)
