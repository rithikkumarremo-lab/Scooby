from __future__ import annotations

import os
from dataclasses import dataclass


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    token: str
    db_path: str
    order: tuple[str, ...]
    free_daily_cap: int          # max requests/day to each free-tier provider
    context_messages: int        # chat history sent to the model
    max_budget_usd: float        # hard ceiling the UI is allowed to set


def load() -> Settings:
    token = os.environ.get("SCOOBY_TOKEN", "")
    if len(token) < 20:
        raise SystemExit(
            "SCOOBY_TOKEN must be set to a secret of at least 20 characters "
            "(it is your only password). Example: openssl rand -hex 24"
        )
    order = tuple(
        p.strip().lower()
        for p in os.environ.get(
            "SCOOBY_PROVIDER_ORDER", "gemini,deepseek,grok,openai,claude"
        ).split(",")
        if p.strip()
    )
    return Settings(
        token=token,
        db_path=os.environ.get("SCOOBY_DB", "scooby.db"),
        order=order,
        free_daily_cap=_int("SCOOBY_FREE_DAILY_CAP", 200),
        context_messages=_int("SCOOBY_CONTEXT_MESSAGES", 20),
        max_budget_usd=float(os.environ.get("SCOOBY_MAX_BUDGET_USD", "20")),
    )
