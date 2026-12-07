"""외부 송신 허용 목록 · 송신 기록.

(Teamproject_6 `backend/app/core/egress.py` 의 아이디어를 가져와 이 프로젝트에 맞게 줄임)

LLM 클라이언트의 모든 HTTP 요청은 보내기 직전에 이 검사를 거친다.
- EGRESS_MODE=local_only : 루프백 · 사설망 · 컨테이너 이름(점 없는 호스트)만 허용.
                           Ollama · vLLM 을 사내에서 돌릴 때 "외부 LLM 호출 0건" 을 코드로 보장한다.
- EGRESS_MODE=allowlist  : 위 + 설정한 LLM 주소의 호스트 + EGRESS_ALLOW(쉼표 구분)만 허용 (기본값)
허용 목록 밖이면 요청을 보내지 않고 EgressBlocked 를 던진다.
기록은 호스트별 건수만 남긴다 (본문 · 헤더는 남기지 않음). /healthz 에서 볼 수 있다.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import threading
from collections import Counter
from urllib.parse import urlsplit

import httpx

log = logging.getLogger("secure_autofix.egress")
_lock = threading.Lock()
_counts: Counter[str] = Counter()
_hosts: Counter[str] = Counter()


class EgressBlocked(httpx.TransportError):
    """허용 목록에 없는 외부 호스트로 보내려 함."""


def is_local(host: str | None) -> bool:
    """주소 문자열만 보고 판정한다 (DNS 결과는 보지 않음).
    10진수(134744072) · 0x 표기처럼 IP 를 다르게 쓴 이름은 외부로 본다."""
    host = (host or "").strip("[]").rstrip(".").lower()
    if not host:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if host.isdigit() or host.startswith("0x"):
            return False
        return host == "localhost" or host.endswith((".localhost", ".internal", ".local")) or "." not in host
    return ip.is_loopback or ip.is_private or ip.is_link_local


def mode() -> str:
    return os.getenv("EGRESS_MODE", "allowlist").strip().lower()


def allowed_hosts(*base_urls: str) -> frozenset[str]:
    if mode() == "local_only":
        return frozenset()
    hosts = {h.strip().lower() for h in os.getenv("EGRESS_ALLOW", "").split(",") if h.strip()}
    for url in base_urls:
        h = urlsplit(url).hostname
        if h and not is_local(h):
            hosts.add(h.lower())
    return frozenset(hosts)


def hooks(*base_urls: str) -> dict:
    allow = allowed_hosts(*base_urls)

    def on_request(request: httpx.Request) -> None:
        host = (request.url.host or "").lower()
        kind = "local" if is_local(host) else "external" if host in allow else "blocked"
        with _lock:
            _counts[kind] += 1
            if kind != "local":
                _hosts[f"{kind}:{host}"] += 1
        if kind == "blocked":
            log.warning("외부 송신 차단 (허용 목록 밖) host=%s", host)
            raise EgressBlocked(f"허용 목록에 없는 외부 호스트: {host}", request=request)

    return {"request": [on_request]}


def snapshot() -> dict:
    with _lock:
        return {"mode": mode(), "local": _counts["local"], "external": _counts["external"],
                "blocked": _counts["blocked"], "hosts": dict(_hosts)}


def reset() -> None:
    with _lock:
        _counts.clear()
        _hosts.clear()
