"""OpenAI 호환 HTTP 보안 프록시.

개발자 도구(IDE 플러그인, 스크립트, 에이전트)는 base_url 과 키만 바꾸면 된다.

    export OPENAI_BASE_URL=http://localhost:8080/v1
    export OPENAI_API_KEY=<관리자가 발급한 프록시 키>   # OpenAI SDK 가 Authorization: Bearer 로 보냄

- POST /v1/chat/completions : 요청 마스킹 → 상위 LLM 전달 → 응답 복원
- POST /v1/mask             : 마스킹 결과 미리보기 (디버깅/데모용)
- GET  /healthz             : 상태 + 외부 송신 건수

운영 보호: 요청 본문 상한 PROXY_MAX_BODY_BYTES(기본 1MB, 초과 413),
키별 속도 제한 PROXY_RATE_LIMIT(분당 요청 수, 기본 60, 0 이면 끔, 초과 429).
stream=true 를 지원한다. 청크 경계에서 잘린 토큰은 버퍼에 잠시 남겼다가 복원해서 내보낸다.

인증: PROXY_API_KEYS(쉼표 구분)에 있는 키만 허용한다. 키가 하나도 없으면 모든 요청을 거부한다(fail closed).
로컬 개발에서만 PROXY_INSECURE_NO_AUTH=1 로 끌 수 있고, 이때는 세션 공유도 꺼진다.

세션: 헤더 `X-Session-Id` 를 주면 같은 세션의 요청끼리 토큰 매핑을 공유한다.
세션 저장소는 (호출자 키, 세션 ID) 로 나뉘므로, 다른 사람이 세션 ID 를 알아도 내 원본 값을 복원할 수 없다.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import uuid

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ..llm import LLMClient, OpenAICompatibleClient, egress
from ..masking import Masker, TokenVault, VaultStore, default_detectors
from .gateway import SecureGateway
from .limits import BodySizeLimitMiddleware, RateLimiter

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
               insecure_no_auth: bool | None = None, max_body_bytes: int | None = None,
               rate_limit_per_minute: int | None = None, legend: bool | None = None) -> FastAPI:
    llm = llm or OpenAICompatibleClient()
    masker = masker or Masker(default_detectors(use_ner=os.getenv("PROXY_USE_NER") == "1",
                                                ner_model=os.getenv("PROXY_NER_MODEL")))
    # 범례(구조 정보)는 프록시에서는 기본으로 끈다: 범용 대화에는 수리 이득이 확인되지 않았고 구조 정보도 외부로 나간다
    use_legend = (os.getenv("PROXY_LEGEND") == "1") if legend is None else legend
    gateway = SecureGateway(llm, masker, audit_log or os.getenv("PROXY_AUDIT_LOG"), legend=use_legend)
    vaults = VaultStore(ttl_seconds=int(os.getenv("PROXY_SESSION_TTL", "3600")))
    keys = _load_keys(api_keys)
    no_auth = (os.getenv("PROXY_INSECURE_NO_AUTH") == "1") if insecure_no_auth is None else insecure_no_auth
    app = FastAPI(title="Secure LLM Proxy", version="0.5.0")
    app.state.gateway = gateway
    max_body = int(os.getenv("PROXY_MAX_BODY_BYTES", "1048576")) if max_body_bytes is None else max_body_bytes
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=max_body)
    limiter = RateLimiter(int(os.getenv("PROXY_RATE_LIMIT", "60")) if rate_limit_per_minute is None
                          else rate_limit_per_minute)

    def caller_id(authorization: str | None) -> str | None:
        """호출자 식별자(키의 해시). 인증 실패 시 401. 인증을 끈 경우 None (세션 공유 안 함)."""
        if no_auth:
            return None
        key = (authorization or "").removeprefix("Bearer ").strip()
        if not key or not any(hmac.compare_digest(key, k) for k in keys):
            raise HTTPException(401, "유효한 프록시 키가 필요합니다 (Authorization: Bearer <키>)")
        return hashlib.sha256(key.encode()).hexdigest()[:16]

    def check_rate(caller: str | None, request: Request) -> None:
        key = caller or f"ip:{request.client.host if request.client else '-'}"
        if not limiter.allow(key):
            raise HTTPException(429, "요청이 너무 많습니다. 잠시 후 다시 시도하세요",
                                headers={"Retry-After": "5"})

    @app.get("/healthz")
    def healthz():
        return {"status": "ok", "auth": "disabled" if no_auth else "required", "egress": egress.snapshot()}

    @app.post("/v1/mask")
    def mask_preview(req: MaskRequest, request: Request, authorization: str | None = Header(default=None)):
        check_rate(caller_id(authorization), request)
        res = masker.mask(req.text, TokenVault())
        return {"masked": res.text, "entities": res.counts}

    @app.post("/v1/chat/completions")
    def chat_completions(body: dict, request: Request, x_session_id: str | None = Header(default=None),
                         authorization: str | None = Header(default=None)):
        caller = caller_id(authorization)
        check_rate(caller, request)
        messages = body.get("messages")
        if not isinstance(messages, list):
            raise HTTPException(400, "messages 필드가 필요합니다")
        unsupported = set(body) - ALLOWED_EXTRA - {"messages", "stream", "stream_options"}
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
        if body.get("stream"):
            try:
                pieces = gateway.chat_stream(norm, vault=vault, session_id=x_session_id, **extra)
            except PermissionError as e:
                raise HTTPException(422, str(e)) from e
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            return StreamingResponse(_sse(pieces, extra.get("model", "")), media_type="text/event-stream")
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


def _sse(pieces, model: str):
    """OpenAI chat.completion.chunk 형식의 SSE."""
    cid, created = f"chatcmpl-{uuid.uuid4().hex[:12]}", int(time.time())

    def chunk(delta: dict, finish: str | None = None) -> str:
        data = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
        return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"

    yield chunk({"role": "assistant"})
    for piece in pieces:
        yield chunk({"content": piece})
    yield chunk({}, "stop")
    yield "data: [DONE]\n\n"


def run(host: str = "127.0.0.1", port: int = 8080) -> None:  # pragma: no cover
    import uvicorn
    uvicorn.run(create_app(), host=host, port=port)
