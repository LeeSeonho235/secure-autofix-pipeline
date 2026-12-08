"""외부 송신 허용 목록 · 송신 기록.

(Teamproject_6 `backend/app/core/egress.py` 의 아이디어를 가져와 이 프로젝트에 맞게 줄임)

LLM 클라이언트의 모든 HTTP 요청은 보내기 직전에 이 검사를 거친다.
- EGRESS_MODE=local_only : 루프백 · 사설망 주소만 허용. 이름(ollama, llm.internal)은 실제로 DNS 조회해서
                           나온 IP 가 전부 사설망일 때만 허용하고, 조회에 실패하면 막는다(fail-closed).
                           한계: 검사 시점과 실제 연결 시점 사이에 DNS 응답이 바뀌는 DNS rebinding 은
                           연결 IP 를 고정하지 않는 한 완전히 막을 수 없다. 이름 대신 IP 로 설정하면 이 위험이 없다.
- EGRESS_MODE=allowlist  : 위 + 설정한 LLM 주소의 호스트 + EGRESS_ALLOW(쉼표 구분)만 허용 (기본값)
허용 목록 밖이면 요청을 보내지 않고 EgressBlocked 를 던진다.
기록은 호스트별 건수만 남긴다 (본문 · 헤더는 남기지 않음). /healthz 에서 볼 수 있다.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import socket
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
    """주소 문자열 모양만 보고 판정한다 (DNS 결과는 보지 않음). 실제 송신 판정은 classify() 를 쓴다.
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


_DNS_TTL = 30.0
_dns_cache: dict[str, tuple[float, bool]] = {}


def _resolve(host: str) -> list[str]:
    return [ai[4][0] for ai in socket.getaddrinfo(host, None)]


def resolves_local(host: str, resolver=None, now: float | None = None) -> bool:
    """이름을 실제로 조회해 나온 IP 가 하나도 빠짐없이 루프백 · 사설 · 링크로컬인지. 조회 실패는 False."""
    import time
    now = time.monotonic() if now is None else now
    with _lock:
        hit = _dns_cache.get(host)
        if hit and now - hit[0] < _DNS_TTL:
            return hit[1]
    try:
        addrs = (resolver or _resolve)(host)
        ok = bool(addrs) and all(is_local(a.split("%")[0]) for a in addrs)
    except (OSError, UnicodeError, ValueError):
        ok = False
    with _lock:
        _dns_cache[host] = (now, ok)
    return ok


def classify(host: str, allow: frozenset[str], resolver=None) -> str:
    """local | external | blocked"""
    host = (host or "").strip("[]").rstrip(".").lower()
    try:
        ipaddress.ip_address(host)
        literal = True
    except ValueError:
        literal = False
    if is_local(host) and (literal or resolves_local(host, resolver)):
        return "local"
    return "external" if host in allow else "blocked"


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
        kind = classify(host, allow)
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
        _dns_cache.clear()
