from __future__ import annotations

import math
import os
from dataclasses import dataclass


def _int(name: str, default: int, minimum: int = 1) -> int:
    try:
        value = int(os.environ.get(name, default))
        return value if value >= minimum else default
    except (ValueError, TypeError):
        return default


def _float(name: str, default: float, minimum: float = 0.0) -> float:
    try:
        value = float(os.environ.get(name, default))
        if math.isfinite(value) and value >= minimum:
            return value
        return default
    except (ValueError, TypeError):
        return default


@dataclass(frozen=True)
class Settings:
    token: str
    db_path: str
    order: tuple[str, ...]
    free_daily_cap: int
    context_messages: int
    max_budget_usd: float


def load() -> Settings:
    token = os.environ.get("SCOOBY_TOKEN", "").strip()

    if len(token) < 20:
        raise SystemExit(
            "SCOOBY_TOKEN must contain at least 20 characters."
        )

    order = tuple(
        p.strip().lower()
        for p in os.environ.get(
            "SCOOBY_PROVIDER_ORDER",
            "gemini,deepseek,grok,openai,claude"
        ).split(",")
        if p.strip()
    )

    if not order:
        raise SystemExit("SCOOBY_PROVIDER_ORDER cannot be empty.")

    if len(set(order)) != len(order):
        raise SystemExit("SCOOBY_PROVIDER_ORDER contains duplicates.")

    db_path = os.environ.get("SCOOBY_DB", "scooby.db").strip()

    if not db_path:
        raise SystemExit("SCOOBY_DB cannot be empty.")

    return Settings(
        token=token,
        db_path=db_path,
        order=order,
        free_daily_cap=_int("SCOOBY_FREE_DAILY_CAP", 200),
        context_messages=_int("SCOOBY_CONTEXT_MESSAGES", 20),
        max_budget_usd=_float("SCOOBY_MAX_BUDGET_USD", 0.0),
    )
