"""OpenAI 호환 HTTP 보안 프록시.

개발자 도구(IDE 플러그인, 스크립트, 에이전트)는 base_url 만 이 프록시로 바꾸면 된다.

    export OPENAI_BASE_URL=http://localhost:8080/v1

- POST /v1/chat/completions : 요청 마스킹 → 상위 LLM 전달 → 응답 복원
- POST /v1/mask             : 마스킹 결과 미리보기 (디버깅/데모용)
- GET  /healthz

헤더 `X-Session-Id` 를 주면 같은 세션의 요청끼리 토큰 매핑을 공유한다.
"""

from __future__ import annotations

import os

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from ..llm import LLMClient, OpenAICompatibleClient
from ..masking import Masker, VaultStore, default_detectors
from .gateway import SecureGateway


class MaskRequest(BaseModel):
    text: str


def create_app(llm: LLMClient | None = None, masker: Masker | None = None,
               audit_log: str | None = None) -> FastAPI:
    llm = llm or OpenAICompatibleClient()
    masker = masker or Masker(default_detectors(use_ner=os.getenv("PROXY_USE_NER") == "1",
                                                ner_model=os.getenv("PROXY_NER_MODEL")))
    gateway = SecureGateway(llm, masker, audit_log or os.getenv("PROXY_AUDIT_LOG"))
    vaults = VaultStore(ttl_seconds=int(os.getenv("PROXY_SESSION_TTL", "3600")))
    app = FastAPI(title="Secure LLM Proxy", version="0.1.0")

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.post("/v1/mask")
    def mask_preview(req: MaskRequest):
        from ..masking import TokenVault
        res = masker.mask(req.text, TokenVault())
        return {"masked": res.text, "entities": res.counts}

    @app.post("/v1/chat/completions")
    def chat_completions(body: dict, x_session_id: str | None = Header(default=None)):
        if body.get("stream"):
            raise HTTPException(400, "stream=true 는 아직 지원하지 않습니다 (토큰 경계 복원 문제)")
        messages = body.get("messages")
        if not isinstance(messages, list):
            raise HTTPException(400, "messages 필드가 필요합니다")
        # 멀티모달(content 가 리스트) 은 텍스트 파트만 남긴다
        norm = []
        for m in messages:
            c = m.get("content")
            if isinstance(c, list):
                c = "\n".join(p.get("text", "") for p in c if p.get("type") == "text")
            norm.append({"role": m.get("role", "user"), "content": c or ""})

        extra = {k: v for k, v in body.items() if k not in ("messages", "stream")}
        vault = vaults.get(x_session_id)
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
            "x_masking": {"entities": res.entity_counts, "unknown_tokens": res.unknown_tokens},
        }

    return app


def run(host: str = "0.0.0.0", port: int = 8080) -> None:  # pragma: no cover
    import uvicorn
    uvicorn.run(create_app(), host=host, port=port)
