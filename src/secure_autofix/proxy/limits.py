"""프록시 운영 보호 장치: 요청 본문 크기 제한, 키별 요청 속도 제한, 스트리밍 복원 버퍼."""

from __future__ import annotations

import json
import threading
import time

from ..masking import Masker, TokenVault

# ---------------------------------------------------------------------------
# 요청 본문 크기 제한 (ASGI 미들웨어)
# ---------------------------------------------------------------------------


class BodySizeLimitMiddleware:
    """Content-Length 가 상한을 넘거나, 실제로 받은 본문이 상한을 넘으면 413.
    거대한 messages 로 마스킹 CPU 를 소모시키는 공격을 막는다 (본문을 끝까지 읽기 전에 끊는다)."""

    def __init__(self, app, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or self.max_bytes <= 0:
            return await self.app(scope, receive, send)
        for k, v in scope.get("headers", []):
            if k == b"content-length" and v.isdigit() and int(v) > self.max_bytes:
                return await self._reject(send)

        received = 0

        async def limited_receive():
            nonlocal received
            msg = await receive()
            if msg["type"] == "http.request":
                received += len(msg.get("body", b""))
                if received > self.max_bytes:
                    raise _TooLarge
            return msg

        try:
            await self.app(scope, limited_receive, send)
        except _TooLarge:
            await self._reject(send)

    async def _reject(self, send):
        body = json.dumps({"detail": f"요청 본문이 너무 큽니다 (최대 {self.max_bytes} bytes)"},
                          ensure_ascii=False).encode()
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": body})


class _TooLarge(Exception):
    pass


# ---------------------------------------------------------------------------
# 키별 요청 속도 제한 (토큰 버킷, 메모리)
# ---------------------------------------------------------------------------


class RateLimiter:
    """키마다 분당 per_minute 개. 버킷은 per_minute 개까지 쌓이고 초당 per_minute/60 개씩 찬다.
    프로세스 메모리에만 있으므로 프록시를 여러 대 띄우면 대수만큼 늘어난다 (Redis 등은 향후 과제)."""

    def __init__(self, per_minute: int):
        self.capacity = float(per_minute)
        self.rate = per_minute / 60.0
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> bool:
        if self.capacity <= 0:
            return True
        now = time.monotonic() if now is None else now
        with self._lock:
            tokens, last = self._buckets.get(key, (self.capacity, now))
            tokens = min(self.capacity, tokens + (now - last) * self.rate)
            if tokens < 1:
                self._buckets[key] = (tokens, now)
                return False
            self._buckets[key] = (tokens - 1, now)
            return True


# ---------------------------------------------------------------------------
# 스트리밍 복원
# ---------------------------------------------------------------------------


class StreamRestorer:
    """스트리밍 응답의 토큰을 원래 값으로 복원한다.

    토큰 `[EMAIL_1_3fa9c1]` 이 청크 경계에서 `[EMAIL_1_3f` + `a9c1]` 로 쪼개질 수 있으므로,
    마지막 `[` 이후 아직 `]` 로 닫히지 않은 부분은 버퍼에 남기고 그 앞까지만 복원해서 내보낸다.
    남긴 부분이 max_hold 글자를 넘으면 토큰이 아니라고 보고 그대로 내보낸다 (무한 버퍼링 방지).
    """

    def __init__(self, vault: TokenVault, max_hold: int = 64):
        self.vault = vault
        self.max_hold = max_hold
        self._buf = ""
        self.unknown: list[str] = []

    def feed(self, chunk: str) -> str:
        self._buf += chunk
        cut = self._buf.rfind("[")
        if cut == -1 or "]" in self._buf[cut:] or len(self._buf) - cut > self.max_hold:
            ready, self._buf = self._buf, ""
        else:
            ready, self._buf = self._buf[:cut], self._buf[cut:]
        return self._restore(ready)

    def flush(self) -> str:
        ready, self._buf = self._buf, ""
        return self._restore(ready)

    def _restore(self, text: str) -> str:
        if not text:
            return ""
        out, unknown = Masker.unmask(text, self.vault)
        self.unknown.extend(unknown)
        return out
