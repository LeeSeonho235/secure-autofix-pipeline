"""Shared wire-level limits and errors. No benchmark, approval or persistence imports."""

from __future__ import annotations

import math
from decimal import Decimal

REASONS = frozenset({
    "uncertain", "timeout", "http_429", "http_500", "http_error", "empty",
    "missing_cost", "provider_mismatch", "model_mismatch", "token_limit",
    "overcharge", "invalid_response", "transport", "provider_error", "length",
    "content_filter", "tool_calls", "finish_null", "finish_missing", "finish_unknown",
})
TERMINAL = {"length": "failed", "content_filter": "blocked"}


class LedgerError(RuntimeError):
    """The current checkpoint cannot authorize the requested operation."""


class BudgetExceeded(LedgerError):
    """Reservation denied before sending anything to the provider."""


class PreDispatchStop(RuntimeError):
    """A local limit stopped dispatch. Do not count a request or an exposure."""


def reported_cost(info) -> float | None:
    value = info.get("cost") if isinstance(info, dict) else None
    if type(value) not in (float, int, Decimal):
        return None
    try:
        amount = float(value)
    except (OverflowError, ValueError):
        return None
    return amount if math.isfinite(amount) and amount >= 0 and value >= 0 else None
