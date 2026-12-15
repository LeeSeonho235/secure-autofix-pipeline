"""토큰 ↔ 원본 값 매핑 저장소.

- 같은 세션에서 같은 값은 항상 같은 토큰을 받는다 (예: 같은 이메일 → [EMAIL_1]).
  그래야 LLM 이 "같은 사람/같은 키" 라는 관계를 이해하고, 여러 번 호출해도 일관된다.
- 토큰에는 세션마다 다른 6자리 태그가 붙는다 (예: [EMAIL_1_a3f9c2]).
  원본 코드에 이미 "[EMAIL_1]" 같은 문자열이 있어도 실제 값의 토큰과 겹치지 않는다.
- 원본 값은 프로세스 메모리에만 존재하며 디스크/로그에 기록하지 않는다.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time
from collections import Counter


class TokenVault:
    def __init__(self) -> None:
        self._value_to_token: dict[tuple[str, str], str] = {}
        self._token_to_value: dict[str, str] = {}
        self._counters: Counter[str] = Counter()
        self._lock = threading.Lock()
        self.tag = secrets.token_hex(3)  # 세션마다 다른 6자리 (토큰 충돌 · 추측 방지)
        # 감사 로그 지문용 키. 고정 키(AUDIT_HMAC_KEY)를 주면 세션 간 지문 비교 가능, 없으면 세션마다 무작위
        self._salt = os.getenv("AUDIT_HMAC_KEY", "").encode() or secrets.token_bytes(16)

    def tokenize(self, entity: str, value: str) -> str:
        key = (entity, value)
        with self._lock:
            if key in self._value_to_token:
                return self._value_to_token[key]
            self._counters[entity] += 1
            token = f"[{entity}_{self._counters[entity]}_{self.tag}]"
            self._value_to_token[key] = token
            self._token_to_value[token] = value
            return token

    def known_values(self) -> list[tuple[str, str]]:
        """(엔티티, 원래 값) 목록. 같은 세션의 앞 메시지에서 잡힌 값을 뒤 메시지에서도 가리는 데 쓴다."""
        with self._lock:
            return list(self._value_to_token)

    def lookup(self, token: str) -> str | None:
        return self._token_to_value.get(token)

    @property
    def tokens(self) -> dict[str, str]:
        return dict(self._token_to_value)

    def stats(self) -> dict[str, int]:
        return dict(self._counters)

    def fingerprints(self) -> dict[str, str]:
        """감사 로그용: 토큰 → 원본 값의 HMAC-SHA256 앞 12자.
        솔트 없는 해시는 전화번호(약 10^8가지)처럼 경우의 수가 적은 값이 금방 역산되므로 키를 섞는다."""
        return {t: hmac.new(self._salt, v.encode(), hashlib.sha256).hexdigest()[:12]
                for t, v in self._token_to_value.items()}

    def __len__(self) -> int:
        return len(self._token_to_value)


class VaultStore:
    """세션 ID 별 TokenVault 보관 (TTL 만료). 프록시가 여러 요청에 걸쳐 같은 매핑을 쓰도록 한다."""

    def __init__(self, ttl_seconds: int = 3600) -> None:
        self.ttl = ttl_seconds
        self._vaults: dict[str, tuple[TokenVault, float]] = {}
        self._lock = threading.Lock()

    def get(self, session_id: str | None) -> TokenVault:
        if not session_id:
            return TokenVault()
        now = time.time()
        with self._lock:
            self._evict(now)
            vault, _ = self._vaults.get(session_id, (TokenVault(), now))
            self._vaults[session_id] = (vault, now)
            return vault

    def drop(self, session_id: str) -> None:
        with self._lock:
            self._vaults.pop(session_id, None)

    def _evict(self, now: float) -> None:
        expired = [k for k, (_, ts) in self._vaults.items() if now - ts > self.ttl]
        for k in expired:
            del self._vaults[k]
