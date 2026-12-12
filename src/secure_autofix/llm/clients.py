"""외부 LLM 클라이언트.

모든 클라이언트는 `complete(messages) -> str` 하나만 구현한다.
messages 는 OpenAI 형식: [{"role": "system"|"user"|"assistant", "content": "..."}]
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Protocol

import httpx

from . import egress

Messages = list[dict[str, str]]


def clean_key(key: str) -> str:
    return key.strip().strip("'\"").strip()


class LLMClient(Protocol):
    def complete(self, messages: Messages, **kwargs) -> str: ...


def _extra_body() -> dict:
    """LLM_EXTRA_BODY: 요청 본문에 더할 JSON (예: OpenRouter 의 provider 고정 · reasoning 끄기).
    평가 조건을 실행 전에 고정해 두는 용도. model · messages 는 덮어쓸 수 없다."""
    raw = os.getenv("LLM_EXTRA_BODY", "").strip()
    if not raw:
        return {}
    body = json.loads(raw)
    if not isinstance(body, dict):
        raise ValueError("LLM_EXTRA_BODY 는 JSON 객체여야 합니다")
    for k in ("model", "messages", "stream"):
        body.pop(k, None)
    return body


class OpenAICompatibleClient:
    """OpenAI Chat Completions 호환 API (OpenAI, Azure 호환 게이트웨이, vLLM, Ollama 등)."""

    def __init__(self, base_url: str | None = None, api_key: str | None = None,
                 model: str | None = None, timeout: float = 120.0,
                 transport: httpx.BaseTransport | None = None):
        self.base_url = (base_url or os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        # 붙여넣을 때 섞여 들어간 앞뒤 공백 · 줄바꿈 · 따옴표 제거 (HTTP 헤더에 넣을 수 없는 문자)
        self.api_key = clean_key(api_key or os.getenv("LLM_API_KEY", ""))
        self.model = (model or os.getenv("LLM_MODEL", "gpt-4o-mini")).strip()
        self.timeout = timeout
        self.extra_body = _extra_body()
        self.last_provider = ""
        self._http = httpx.Client(timeout=timeout, transport=transport,
                                  event_hooks=egress.hooks(self.base_url))

    def raw_chat(self, payload: dict) -> dict:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        r = self._http.post(f"{self.base_url}/chat/completions", json=payload, headers=headers)
        r.raise_for_status()
        return r.json()

    def complete(self, messages: Messages, **kwargs) -> str:
        payload = {**self.extra_body, "model": kwargs.pop("model", self.model), "messages": messages,
                   "temperature": kwargs.pop("temperature", 0.1), **kwargs}
        data = self.raw_chat(payload)
        usage = dict(data.get("usage") or {})   # 평가 스크립트의 토큰 집계용
        details = usage.get("completion_tokens_details") or {}
        usage["reasoning_tokens"] = int(details.get("reasoning_tokens") or 0)
        self.last_usage = usage
        self.last_provider = str(data.get("provider") or "")   # OpenRouter 가 실제로 보낸 제공사
        return data["choices"][0]["message"].get("content") or ""

    def stream(self, messages: Messages, **kwargs) -> Iterator[str]:
        """SSE 스트리밍. 텍스트 조각(delta.content)만 순서대로 내보낸다."""
        payload = {**self.extra_body, "model": kwargs.pop("model", self.model), "messages": messages,
                   "temperature": kwargs.pop("temperature", 0.1), **kwargs, "stream": True}
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        with self._http.stream("POST", f"{self.base_url}/chat/completions", json=payload,
                               headers=headers) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                for choice in json.loads(data).get("choices", []):
                    if piece := (choice.get("delta") or {}).get("content"):
                        yield piece


class AnthropicClient:
    """Anthropic Messages API."""

    API_URL = "https://api.anthropic.com/v1/messages"

    def __init__(self, api_key: str | None = None, model: str | None = None,
                 max_tokens: int = 4096, timeout: float = 120.0,
                 transport: httpx.BaseTransport | None = None):
        self.api_key = clean_key(api_key or os.getenv("ANTHROPIC_API_KEY", ""))
        self.model = model or os.getenv("LLM_MODEL", "claude-sonnet-5-5")
        self.max_tokens = max_tokens
        self.timeout = timeout
        self._http = httpx.Client(timeout=timeout, transport=transport,
                                  event_hooks=egress.hooks(self.API_URL))

    def complete(self, messages: Messages, **kwargs) -> str:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        convo = [m for m in messages if m["role"] != "system"]
        r = self._http.post(
            self.API_URL,
            headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01"},
            json={"model": self.model, "max_tokens": self.max_tokens, "system": system,
                  "messages": convo},
        )
        r.raise_for_status()
        return "".join(b.get("text", "") for b in r.json()["content"])


class ScriptedLLM:
    """테스트/데모용 가짜 LLM.

    - 미리 정한 응답을 순서대로 돌려준다 (또는 함수로 응답 생성).
    - 받은 프롬프트를 전부 기록 → "외부로 나간 데이터에 원본 PII 가 없는지" 검증할 수 있다.
    """

    def __init__(self, responses: list[str] | Callable[[Messages], str], stream_chunk: int = 7):
        self._responses = responses
        self.calls: list[Messages] = []
        self.stream_chunk = stream_chunk  # stream() 이 응답을 몇 글자씩 자를지 (토큰 경계 테스트용)

    @classmethod
    def from_file(cls, path: str | Path) -> ScriptedLLM:
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def complete(self, messages: Messages, **kwargs) -> str:
        self.calls.append([dict(m) for m in messages])
        if callable(self._responses):
            return self._responses(messages)
        idx = min(len(self.calls) - 1, len(self._responses) - 1)
        return self._responses[idx]

    def stream(self, messages: Messages, **kwargs) -> Iterator[str]:
        text = self.complete(messages, **kwargs)
        for i in range(0, len(text), self.stream_chunk):
            yield text[i:i + self.stream_chunk]

    def all_outbound_text(self) -> str:
        return "\n".join(m["content"] for call in self.calls for m in call)


def build_client(kind: str, **kwargs) -> LLMClient:
    kind = kind.lower()
    if kind in ("openai", "openai-compatible", "vllm", "ollama"):
        return OpenAICompatibleClient(**kwargs)
    if kind == "anthropic":
        return AnthropicClient(**kwargs)
    if kind in ("mock", "scripted"):
        path = kwargs.get("responses_file")
        if not path:
            raise ValueError("mock LLM 은 responses_file 이 필요합니다")
        return ScriptedLLM.from_file(path)
    raise ValueError(f"알 수 없는 LLM 종류: {kind}")
