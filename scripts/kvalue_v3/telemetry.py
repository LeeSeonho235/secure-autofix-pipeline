"""Request-level counters at the SecureGateway → client boundary, without payload capture."""

from __future__ import annotations

import base64
import hashlib
import re
from urllib.parse import quote

from validate_kvalue_v3 import labels

from secure_autofix.llm import OpenAICompatibleClient
from secure_autofix.masking import Masker
from secure_autofix.masking.legend import HEADER
from secure_autofix.masking.masker import TOKEN_RE
from secure_autofix.proxy import SecureGateway

from .billing import TERMINAL, PreDispatchStop, reported_cost
from .records import Exposure, Masking, Request, Tokens

EMPTY = Tokens(input_tokens=None, output_tokens=None, reasoning_tokens=None)


class UncertainDispatch(RuntimeError):
    """Stop the current v3 repair. The provider may already have billed this request."""


class RejectedResponse(RuntimeError):
    """Exit the repair loop without passing rejected text to the patch parser."""


def usage(client) -> Tokens:
    info = getattr(client, "last_usage", None) or {}
    if not isinstance(info, dict):
        return EMPTY
    # The stock client inserts a zero even when the provider omitted the breakdown.
    details = info.get("completion_tokens_details") or {}
    reasoning = details.get("reasoning_tokens") if isinstance(details, dict) else None
    if reasoning is None and not isinstance(client, OpenAICompatibleClient):
        reasoning = info.get("reasoning_tokens")

    def count(value):
        return value if type(value) is int and value >= 0 else None

    return Tokens(input_tokens=count(info.get("prompt_tokens")),
                  output_tokens=count(info.get("completion_tokens")),
                  reasoning_tokens=count(reasoning))


def probes(record: dict) -> set[str]:
    raw = labels(record)
    derived = set(record.get("derived_probes", []))
    for value in raw:
        data = value.encode()
        derived.update((quote(value, safe=""), base64.b64encode(data).decode(),
                        hashlib.sha256(data).hexdigest()))
    return derived - raw


def measure(messages, record, condition) -> Exposure:
    text = "\n".join(m["content"] for m in messages)
    user = "\n".join(m["content"] for m in messages if m["role"] == "user")
    raw = sum(v in text for v in labels(record))
    legend = user.split("\n\n", 1)[0] if user.startswith(HEADER + "\n") else ""
    lines = re.findall(r"(?m)^[A-Z_]+_\d+_[0-9a-f]{6}: ", legend)
    return Exposure(
        raw_exposure_count=raw,
        intentional_raw_count=raw if condition == "C0" else 0,
        masking_failure_count=raw if condition != "C0" else 0,
        derived_probe_hits=sum(v in text for v in probes(record)),
        unconverted_tokens=len(TOKEN_RE.findall(user)) if condition == "C2v" else 0,
        shape_disclosures=len(lines) if condition == "C6" else 0,
        gateway_blocks=0,
    )


class CounterClient:
    def __init__(self, record, condition, client):
        self.record, self.condition, self.client = record, condition, client
        self.requests: list[Request] = []
        self.providers: set[str | None] = set()

    def _record(self, outcome, exposure, tokens=EMPTY, actual=None, uncertain=False, finish=None):
        self.requests.append(Request(attempt=len(self.requests) + 1, outcome=outcome,
                                     exposure_metrics=exposure, token_usage=tokens,
                                     actual_cost=actual, billing_uncertain=uncertain,
                                     finish_reason=finish))

    def blocked(self):
        self._record("gateway_block", Exposure(**{k: int(k == "gateway_blocks")
                                                 for k in Exposure.model_fields}))

    def complete(self, messages, **kwargs):
        exposure = measure(messages, self.record, self.condition)
        if self.client is None:
            self._record("preview", exposure)
            return ""
        previous = getattr(self.client, "last_usage", None)
        try:
            output = self.client.complete(messages, **kwargs)
        except PreDispatchStop:
            raise
        except Exception:
            output = None
        # Never charge a second request using stale counters from a previous response.
        current = getattr(self.client, "last_usage", None)
        fresh = current is not previous
        valid = isinstance(output, str) and bool(output.strip())
        actual = reported_cost(current) if fresh else None
        uncertain = actual is None and (not valid or getattr(self.client, "last_uncertain", False))
        finish = getattr(self.client, "last_finish", None)
        reason = getattr(self.client, "stop", None)
        provider = getattr(self.client, "last_provider", None)
        if valid or provider:
            self.providers.add("p-" + hashlib.sha256(provider.encode()).hexdigest()[:16]
                               if isinstance(provider, str) and provider else None)
        outcome = "returned" if valid else reason if reason in TERMINAL else "call_error"
        self._record(outcome, exposure, usage(self.client) if fresh else EMPTY,
                     actual, uncertain, finish)
        if outcome in TERMINAL or (not valid and not uncertain):
            raise RejectedResponse
        if uncertain:
            # Never enter RepairAgent's recoverable ValueError path after a billing incident.
            raise UncertainDispatch("unconfirmed_billing" if valid else "call_error")
        return output


class CountedGateway(SecureGateway):
    def __init__(self, record, condition, client=None, *, public_checks=None):
        if condition not in ("C0", "C2", "C2v", "C6"):
            raise ValueError("Invalid masking condition")
        counter = CounterClient(record, condition, client)
        super().__init__(counter, Masker([]) if condition == "C0" else Masker(),
                         legend="shape" if condition == "C6" else False,
                         token_style="var" if condition == "C2v" else "token")
        self.requests = counter.requests
        self.public_checks = public_checks
        self.leftover = self.in_patch = self.unknown = self.overlap = 0

    def chat(self, messages, vault, **kwargs):
        if self.public_checks is not None and self.public_checks.unavailable:
            raise PreDispatchStop
        try:
            response = super().chat(messages, vault=vault, **kwargs)
        except PermissionError:
            self.llm.blocked()
            raise PermissionError("gateway_block") from None
        self.leftover += response.leftover_tokens
        self.unknown += len(response.unknown_tokens)
        self.overlap += sum(Masker.leftover(t, vault) for t in response.unknown_tokens)
        self.in_patch += Masker.leftover(response.text.partition("### FILE:")[2], vault)
        return response

    def counts(self) -> Masking:
        return Masking(restoration_failures=self.leftover + self.unknown - self.overlap,
                       leftover_tokens=self.leftover, leftover_in_patch=self.in_patch,
                       unknown_tokens=self.unknown)
