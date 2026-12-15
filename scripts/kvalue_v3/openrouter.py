"""A single non-streaming route. Every HTTP attempt needs a durable reservation."""

from __future__ import annotations

import json
import os
import signal
from contextlib import contextmanager
from decimal import ROUND_CEILING, Decimal

import httpx

from secure_autofix.llm import egress

from .billing import REASONS as REASONS
from .billing import BudgetExceeded, PreDispatchStop, reported_cost

MODEL = "anthropic/claude-haiku-5.5"
PROVIDER = "Claude Platform on AWS"
SLUG = "claude-on-aws"
URL = "https://openrouter.ai/api/v1/chat/completions"
TIMEOUT = 120
INPUT_LIMIT, OUTPUT_LIMIT = 32_768, 8192
ENVELOPE = 1024
NUSD = 10**9
# Integer nano-USD per token, from USD 0.10 / 0.50 per million tokens.
INPUT_PRICE, OUTPUT_PRICE = 100, 500
RATES = (INPUT_PRICE / 1000, OUTPUT_PRICE / 1000)
MAXIMUM = INPUT_LIMIT * INPUT_PRICE + OUTPUT_LIMIT * OUTPUT_PRICE
BASE = "python:3.12.14-slim-bookworm@sha256:392307d22300de8b5986851a12d9176dfc0fc073e65bf6523ebd7dcbeb23564e"


def extra_body():
    return {
        "provider": {"only": [SLUG], "order": [SLUG], "allow_fallbacks": False,
                     "max_price": {"prompt": RATES[0], "completion": RATES[1], "request": 0}},
        "max_tokens": OUTPUT_LIMIT,
    }


def config():
    return {"url": URL, "model": MODEL, "provider": PROVIDER, "extra_body": extra_body(),
            "temperature": 0.1, "timeout_s": TIMEOUT, "input_limit": INPUT_LIMIT,
            "input_envelope": ENVELOPE, "base_image": BASE, "sandbox_timeout_s": 120}


def pinned(client):
    # Canonical JSON distinguishes false from 0, and rejects additional nested options.
    return (type(client) is Router and client.model == MODEL and client.timeout == TIMEOUT
            and client.synthetic is client.ledger.meta["synthetic"]
            and client.ledger.meta["config"] == config()
            and ((type(client.transport) is httpx.MockTransport and client._key is None)
                 if client.synthetic else (client.transport is None and bool(client._key)))
            and json.dumps(client.extra_body, sort_keys=True, allow_nan=False)
            == json.dumps(extra_body(), sort_keys=True))


def input_bound(messages):
    # Bound the serialized text conservatively. This is not measured provider usage.
    encoded = json.dumps(messages, ensure_ascii=False, separators=(",", ":")).encode()
    return len(encoded) + ENVELOPE


def _actual(info):
    if reported_cost(info) is None:
        return None
    return int((Decimal(str(info["cost"])) * NUSD).to_integral_value(rounding=ROUND_CEILING))


def _finish(choice):
    if "finish_reason" not in choice:
        return "missing"
    raw = choice["finish_reason"]
    if raw is None:
        return "null"
    # Unknown upstream strings are untrusted, even when they look like our sentinels.
    return raw if raw in ("stop", "length", "error", "content_filter", "tool_calls") else "unknown"


@contextmanager
def _deadline(live):
    """Linux main-thread wall clock deadline in addition to HTTPX operation timeouts."""
    if not live:
        yield
        return

    def expired(*_):
        raise TimeoutError

    previous = signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, TIMEOUT)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


class Router:
    model = MODEL
    timeout = TIMEOUT

    def __init__(self, ledger, *, transport=None, key=None):
        self.ledger = ledger
        self.synthetic = ledger.meta["synthetic"]
        if ledger.meta["config"] != config():
            raise ValueError("Ledger configuration mismatch")
        if self.synthetic:
            if type(transport) is not httpx.MockTransport or key is not None:
                raise ValueError("Missing isolated mock transport")
        elif (transport is not None or not key or "GITHUB_ACTIONS" in os.environ
              or "CI" in os.environ or os.getenv("LLM_EXTRA_BODY")):
            raise ValueError("Live execution disabled")
        self.extra_body = extra_body()
        self.transport = transport
        self._key = key
        self.stop = None

    def _post(self, messages):
        headers = {} if self.synthetic else {"Authorization": f"Bearer {self._key}"}
        payload = {"model": MODEL, "temperature": 0.1, "messages": messages, **extra_body()}
        hooks = {} if self.synthetic else egress.hooks(URL)
        with _deadline(not self.synthetic), httpx.Client(
            timeout=TIMEOUT, transport=self.transport, event_hooks=hooks,
            follow_redirects=False, trust_env=False,
        ) as http:
            response = http.post(URL, json=payload, headers=headers)
            response.raise_for_status()
            return json.loads(response.content, parse_float=Decimal)

    def _observe(self, data):
        """Extract accounting and allowlisted identity fields before rejecting any response."""
        if not isinstance(data, dict):
            return None
        self.last_usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        self.last_model_ok = data.get("model") == MODEL
        self.last_provider = PROVIDER if data.get("provider") == PROVIDER else None
        choices = data.get("choices")
        if isinstance(choices, list) and len(choices) == 1 and isinstance(choices[0], dict):
            self.last_finish = _finish(choices[0])
            return choices[0]
        return None

    def _read(self, data):
        choice = self._observe(data)
        if not isinstance(data, dict):
            return "invalid_response", None
        if data.get("error") is not None or (choice and choice.get("error") is not None):
            return "provider_error", None
        if not self.last_provider:
            return "provider_mismatch", None
        if not self.last_model_ok:
            return "model_mismatch", None
        if choice is None:
            return "invalid_response", None
        for field, limit in (("prompt_tokens", INPUT_LIMIT), ("completion_tokens", OUTPUT_LIMIT)):
            count = self.last_usage.get(field)
            if count is not None and (type(count) is not int or not 0 <= count <= limit):
                return "token_limit", None
        if self.last_finish != "stop":
            reason = {"error": "provider_error", "null": "finish_null", "missing": "finish_missing",
                      "unknown": "finish_unknown"}.get(self.last_finish, self.last_finish)
            return reason, None
        message = choice.get("message")
        if not isinstance(message, dict) or message.get("role", "assistant") != "assistant":
            return "invalid_response", None
        if message.get("tool_calls") or message.get("function_call") or message.get("refusal"):
            return "invalid_response", None
        text = message.get("content")
        if not isinstance(text, str) or not text.strip():
            return "empty", None
        return None, text

    def complete(self, messages, **kwargs):
        self.last_usage, self.last_provider, self.last_uncertain = None, None, False
        self.last_finish, self.last_model_ok = None, None
        if self.stop or kwargs or not pinned(self) or input_bound(messages) > INPUT_LIMIT:
            self.stop = self.stop or "preflight"
            raise PreDispatchStop
        try:
            self.ledger.reserve(INPUT_LIMIT * INPUT_PRICE + OUTPUT_LIMIT * OUTPUT_PRICE)
        except BudgetExceeded:
            self.stop = "budget"
            raise PreDispatchStop from None
        except Exception:
            self.stop = "checkpoint"
            raise PreDispatchStop from None
        # After reserve() there is never another send on any exceptional path.
        text = None
        try:
            reason, text = self._read(self._post(messages))
        except (httpx.TimeoutException, TimeoutError):
            reason = "timeout"
        except httpx.HTTPStatusError as exc:
            reason = {429: "http_429", 500: "http_500"}.get(exc.response.status_code, "http_error")
            try:
                self._observe(json.loads(exc.response.content, parse_float=Decimal))
            except (ValueError, RecursionError):
                pass
        except httpx.TransportError:
            reason = "transport"
        except Exception:
            reason = "invalid_response"
        actual = _actual(self.last_usage)
        if actual is None:
            reason = reason or "missing_cost"
        elif actual > MAXIMUM:
            reason, text = "overcharge", None
        provider_ok = True if self.last_provider else False if reason == "provider_mismatch" else None
        self.stop = reason
        self.last_uncertain = actual is None
        self.ledger.settle(actual, uncertain=self.last_uncertain, reason=reason or "uncertain",
                           provider_ok=provider_ok)
        if text is None:
            raise RuntimeError("Unusable provider response")
        # CounterClient counts valid text with missing cost, then stops before applying it.
        return text
