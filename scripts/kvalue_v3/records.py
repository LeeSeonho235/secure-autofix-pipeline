"""Closed dashboard contract. Only controlled identifiers, flags and counters cross the boundary."""

from __future__ import annotations

from decimal import Decimal
from statistics import fmean
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .billing import TERMINAL

Count = Annotated[int, Field(ge=0)]
Amount = Annotated[float, Field(ge=0)]
Condition = Literal["C0", "C2", "C2v", "C6"]
Bug = Literal[
    "pydantic_luhn_carry", "email_role_typo", "email_domain_length",
    "pydantic_name_email_quote", "mastercard_bin_overmatch", "email_local_64_octets",
    "domain_label_63",
]


class Aggregate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, frozen=True,
                              hide_input_in_errors=True)


class Tokens(Aggregate):
    input_tokens: Count | None
    output_tokens: Count | None
    reasoning_tokens: Count | None


class Exposure(Aggregate):
    raw_exposure_count: Count
    intentional_raw_count: Count
    masking_failure_count: Count
    derived_probe_hits: Count
    unconverted_tokens: Count
    shape_disclosures: Count
    gateway_blocks: Count


class Masking(Aggregate):
    restoration_failures: Count
    leftover_tokens: Count
    leftover_in_patch: Count
    unknown_tokens: Count

    @model_validator(mode="after")
    def consistent(self):
        if (self.leftover_in_patch > self.leftover_tokens
                or not max(self.leftover_tokens, self.unknown_tokens) <= self.restoration_failures
                <= self.leftover_tokens + self.unknown_tokens):
            raise ValueError("Invalid restoration counts")
        return self


class Request(Aggregate):
    attempt: Annotated[int, Field(ge=1, le=3)]
    outcome: Literal["returned", "call_error", "length", "content_filter", "gateway_block", "preview"]
    finish_reason: Literal["stop", "length", "error", "content_filter", "tool_calls",
                           "null", "missing", "unknown"] | None = None
    exposure_metrics: Exposure
    token_usage: Tokens
    actual_cost: Amount | None = None
    billing_uncertain: bool | None = None  # Absent from phase 2/3 records.

    @model_validator(mode="after")
    def valid_request(self):
        counts = self.exposure_metrics
        if counts.gateway_blocks != int(self.outcome == "gateway_block"):
            raise ValueError("Invalid block count")
        # A rejected response can still contain usage and a reported charge.
        if self.outcome in ("preview", "gateway_block") and (
            self.actual_cost is not None or self.billing_uncertain or self.finish_reason is not None
            or any(v is not None for v in self.token_usage.model_dump().values())
        ):
            raise ValueError("An unsent request cannot have usage or billing")
        if self.outcome == "returned" and self.finish_reason not in (None, "stop"):
            raise ValueError("Incomplete response cannot be returned")
        if self.outcome in TERMINAL and self.finish_reason != self.outcome:
            raise ValueError("Inconsistent termination")
        if self.outcome == "call_error" and self.billing_uncertain is False and self.actual_cost is None:
            raise ValueError("Unpriced errors require reconciliation")
        if self.finish_reason is not None and self.billing_uncertain is not (self.actual_cost is None):
            raise ValueError("Inconsistent charge status")
        if self.outcome == "gateway_block" and sum(counts.model_dump().values()) != 1:
            raise ValueError("Blocked request was not sent")
        return self


class Cost(Aggregate):
    currency: Literal["USD"]
    estimated_cost: Amount | None
    actual_cost: Amount | None = None


def request_counts(requests: list[Request]) -> dict[str, int]:
    returned = sum(r.outcome == "returned" for r in requests)
    sent = sum(r.outcome not in ("preview", "gateway_block") for r in requests)
    uncertain = sum(r.billing_uncertain if r.billing_uncertain is not None else r.outcome == "call_error"
                    for r in requests)
    return {"api_requests": sent, "valid_responses": returned,
            "uncertain_requests": uncertain}


class Row(Aggregate):
    experiment_id: Literal["v3-dry-v1", "v3-synthetic-v1", "v3-model-v1"]
    kind: Literal["dry_run", "synthetic", "model"]
    synthetic: bool
    bug_id: Bug
    condition: Condition
    repetition: Annotated[int, Field(ge=1, le=3)]
    model: Literal["offline", "synthetic", "anthropic/claude-haiku-5.5"]
    provider: Annotated[str, Field(pattern=r"^p-[0-9a-f]{16}$")] | None = None
    status: Literal["dry_run", "fixed", "failed", "blocked", "infra_error"]
    public_test_result: Literal["passed", "failed", "not_run", "unverified"]
    hidden_test_result: Literal["passed", "failed", "not_run", "infra_error"]
    verification_status: Literal["structured", "exit_code_only", "not_run"]
    first_attempt_success: bool | None
    final_success: bool | None
    hidden_test_success: bool | None
    public_pass_hidden_fail: bool | None
    repair_attempts: Annotated[int, Field(ge=0, le=3)]
    api_requests: Annotated[int, Field(ge=0, le=3)]
    valid_responses: Annotated[int, Field(ge=0, le=3)]
    uncertain_requests: Annotated[int, Field(ge=0, le=3)]
    execution_time: Amount | None
    masking_metrics: Masking
    exposure_metrics: Exposure
    token_usage: Tokens
    cost: Cost
    requests: Annotated[list[Request], Field(max_length=3)]

    @model_validator(mode="after")
    def consistent(self):
        expected = {
            "dry_run": ("v3-dry-v1", "offline", True),
            "synthetic": ("v3-synthetic-v1", "synthetic", True),
            "model": ("v3-model-v1", "anthropic/claude-haiku-5.5", False),
        }
        if expected[self.kind] != (self.experiment_id, self.model, self.synthetic):
            raise ValueError("Inconsistent experiment identity")
        if [r.attempt for r in self.requests] != list(range(1, len(self.requests) + 1)):
            raise ValueError("Invalid request order")
        if any(getattr(self, k) != v for k, v in request_counts(self.requests).items()):
            raise ValueError("Inconsistent request counts")
        terminal = [r for r in self.requests if r.outcome in TERMINAL]
        if terminal and (terminal != self.requests[-1:] or self.status != TERMINAL[terminal[0].outcome]
                         or any(r.outcome != "returned" or r.billing_uncertain for r in self.requests[:-1])):
            raise ValueError("Terminal response cannot be retried or scored as successful")
        if (any(r.outcome == "call_error" for r in self.requests)
                or (self.uncertain_requests and not terminal)) and self.status != "infra_error":
            raise ValueError("Uncertain request cannot be scored")
        if self.token_usage != totals(self.requests) or self.exposure_metrics != exposure(self.requests):
            raise ValueError("Inconsistent counter totals")
        if self.cost.actual_cost != actual_total(self.requests):
            raise ValueError("Inconsistent reported cost")
        if self.cost.estimated_cost is not None and None in (
            self.token_usage.input_tokens, self.token_usage.output_tokens
        ):
            raise ValueError("Cannot estimate cost without usage")
        if self.kind != "model" and self.provider is not None:
            raise ValueError("Unexpected provider")
        for request in self.requests:
            e = request.exposure_metrics
            if (e.intentional_raw_count != (e.raw_exposure_count if self.condition == "C0" else 0)
                    or e.masking_failure_count != (0 if self.condition == "C0" else e.raw_exposure_count)
                    or (e.unconverted_tokens and self.condition != "C2v")
                    or (e.shape_disclosures and self.condition != "C6")):
                raise ValueError("Inconsistent exposures")
        if self.kind == "dry_run":
            outcomes = {"dry_run": ["preview"], "blocked": ["gateway_block"], "infra_error": []}
            if (self.status not in ("dry_run", "infra_error", "blocked") or self.repair_attempts
                    or self.execution_time is not None or self.verification_status != "not_run"
                    or [r.outcome for r in self.requests] != outcomes[self.status]
                    or self.first_attempt_success is not None or self.final_success is not None
                    or self.public_pass_hidden_fail is not None or self.cost.estimated_cost is not None
                    or self.public_test_result != "not_run" or self.hidden_test_result != "not_run"):
                raise ValueError("A preview cannot score a repair")
        else:
            first, final = successes(self.status, self.repair_attempts, self.verification_status)
            if (self.kind == "model" and self.status != "infra_error" and self.provider is None
                    and self.api_requests):
                raise ValueError("Missing provider identity")
            if (self.repair_attempts != len(self.requests)
                    or any(r.outcome == "preview" for r in self.requests)
                    or (self.status == "fixed" and (not final or self.requests[-1].outcome != "returned"))
                    or (self.status == "blocked" and (not self.requests
                        or self.requests[-1].outcome not in ("gateway_block", "content_filter")))
                    or (self.status == "failed" and not self.repair_attempts)):
                raise ValueError("Inconsistent attempts")
            public = "passed" if final else "unverified" if self.status == "infra_error" else "failed"
            if (self.status == "dry_run" or first != self.first_attempt_success
                    or final != self.final_success or self.public_test_result != public
                    or (self.hidden_test_result != "not_run") != final
                    or self.public_pass_hidden_fail != (final and self.hidden_test_result == "failed")):
                raise ValueError("Inconsistent outcome")
        if self.hidden_test_success != {"passed": True, "failed": False}.get(self.hidden_test_result):
            raise ValueError("Inconsistent hidden verdict")
        return self


def successes(status, attempts, verification) -> tuple[bool, bool]:
    final = status == "fixed" and 1 <= attempts <= 3 and verification == "structured"
    return final and attempts == 1, final


def complete_sum(values):
    return sum(values) if values and None not in values else None


def totals(requests: list[Request]) -> Tokens:
    sent = [r.token_usage for r in requests if r.outcome not in ("preview", "gateway_block")]
    return Tokens(**{k: complete_sum([getattr(v, k) for v in sent]) for k in Tokens.model_fields})


def exposure(requests: list[Request]) -> Exposure:
    return Exposure(**{k: sum(getattr(r.exposure_metrics, k) for r in requests)
                       for k in Exposure.model_fields})


def money_total(values):
    if not values or None in values:
        return None
    return float(sum(Decimal(str(v)) for v in values))


def actual_total(requests: list[Request]) -> float | None:
    return money_total([r.actual_cost for r in requests if r.outcome not in ("preview", "gateway_block")])


def cost(tokens: Tokens, rates: tuple[float, float] | None, requests: list[Request] | None = None) -> Cost:
    amount = None
    if rates is not None and tokens.input_tokens is not None and tokens.output_tokens is not None:
        amount = (rates[0] * tokens.input_tokens + rates[1] * tokens.output_tokens) / 1_000_000
    return Cost(currency="USD", estimated_cost=amount, actual_cost=actual_total(requests or []))


def checked(data: dict) -> dict:
    """Never include the rejected payload in an exception, log or persisted result."""
    try:
        # Phase 2 checkpoints predate the three counters. Upgrade only the
        # complete legacy shape in memory. Never rewrite archived results.
        if isinstance(data, dict) and data.keys().isdisjoint(
            {"api_requests", "valid_responses", "uncertain_requests"}
        ):
            counts = request_counts([Request.model_validate(r) for r in data["requests"]])
            data = {**data, **counts}
            if counts["uncertain_requests"] and data.get("status") in ("fixed", "failed", "blocked"):
                data.update(status="infra_error", public_test_result="unverified",
                            hidden_test_result="not_run", hidden_test_success=None,
                            first_attempt_success=False, final_success=False,
                            public_pass_hidden_fail=False)
        return Row.model_validate(data).model_dump(mode="json", exclude_unset=True)
    except (ValueError, TypeError, KeyError):
        raise ValueError("Invalid v3 result") from None


def resources(rows: list[dict]) -> dict:
    """RQ4, within a condition. Missing values never become zero."""
    metrics = {k: [] for k in ("repair_attempts", "api_requests", "valid_responses",
                                "uncertain_requests", "execution_time", "estimated_cost", "actual_cost",
                                *Tokens.model_fields, *Masking.model_fields, *Exposure.model_fields)}
    for data in rows:
        row = checked(data)
        values = {**row, **row["cost"], **row["token_usage"], **row["masking_metrics"],
                  **row["exposure_metrics"]}
        for key, column in metrics.items():
            column.append(values.get(key))  # Older rows have no actual_cost.
    result = {}
    for key, column in metrics.items():
        total = money_total(column) if key in ("actual_cost", "estimated_cost") else complete_sum(column)
        result[key] = {"observed": len(column) - column.count(None), "total": total,
                       "mean": fmean(column) if total is not None else None}
    return result
