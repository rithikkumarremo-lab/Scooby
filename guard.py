"""Cost control. Paid providers are blocked until the owner explicitly
approves them AND sets a daily USD limit. Free-tier providers have a daily
request cap. Nothing in SCOOBY creates paid cloud resources by itself."""
from __future__ import annotations

from .store import Store


class CostGuard:
    def __init__(self, store: Store, free_daily_cap: int, max_budget: float) -> None:
        self.store, self.free_cap, self.max_budget = store, free_daily_cap, max_budget

    @property
    def paid_approved(self) -> bool:
        return self.store.get_setting("paid_approved", "0") == "1"

    @property
    def daily_limit(self) -> float:
        try:
            return float(self.store.get_setting("daily_usd_limit", "0"))
        except ValueError:
            return 0.0

    def set_budget(self, approve_paid: bool, daily_usd_limit: float) -> None:
        if not (0 <= daily_usd_limit <= self.max_budget):
            raise ValueError(f"daily_usd_limit must be between 0 and {self.max_budget}")
        self.store.set_setting("paid_approved", "1" if approve_paid else "0")
        self.store.set_setting("daily_usd_limit", repr(float(daily_usd_limit)))

    def paid_spent_today(self, paid_names: set[str]) -> float:
        u = self.store.usage_today()
        return sum(v["cost_usd"] for k, v in u.items() if k in paid_names)

    def check(self, name: str, free: bool, paid_names: set[str]) -> str | None:
        """Return None if allowed, otherwise the reason it is blocked."""
        used = self.store.usage_today().get(name, {"requests": 0})
        if free:
            if used["requests"] >= self.free_cap:
                return f"free daily cap ({self.free_cap}) reached"
            return None
        if not self.paid_approved:
            return "paid provider not approved"
        if self.daily_limit <= 0:
            return "daily limit is $0"
        if self.paid_spent_today(paid_names) >= self.daily_limit:
            return "daily spending limit reached"
        return None
