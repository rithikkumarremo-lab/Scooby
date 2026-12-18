@property
def paid_approved(self) -> bool:
    return self.store.get_setting("paid_approved", "0") == "1"

@property
def daily_limit(self) -> float:
    try:
        value = float(
            self.store.get_setting("daily_usd_limit", "0")
        )
        return value if math.isfinite(value) and value >= 0 else 0.0
    except (ValueError, TypeError):
        return 0.0

def set_budget(
    self,
    approve_paid: bool,
    daily_usd_limit: float
) -> None:
    if not isinstance(approve_paid, bool):
        raise ValueError("Approval must be true or false.")

    if isinstance(daily_usd_limit, bool):
        raise ValueError("Invalid daily budget.")

    try:
        limit = float(daily_usd_limit)
    except (ValueError, TypeError):
        raise ValueError("Invalid daily budget.") from None

    if not math.isfinite(limit):
        raise ValueError("Daily budget must be finite.")

    if not 0 <= limit <= self.max_budget:
        raise ValueError(
            f"Daily limit must be between $0 and ${self.max_budget}."
        )

    if not approve_paid:
        limit = 0.0

    self.store.set_setting(
        "paid_approved",
        "1" if approve_paid else "0"
    )
    self.store.set_setting(
        "daily_usd_limit",
        repr(limit)
    )

def paid_spent_today(self, paid_names: set[str]) -> float:
    usage = self.store.usage_today()

    return sum(
        max(0.0, float(data.get("cost_usd", 0)))
        for name, data in usage.items()
        if name in paid_names
    )

def check(
    self,
    name: str,
    free: bool,
    paid_names: set[str]
) -> str | None:
    """Return a blocking reason, or None if the request is allowed."""

    usage = self.store.usage_today().get(
        name,
        {"requests": 0}
    )

    requests = int(usage.get("requests", 0))

    if free:
        if self.free_cap <= 0:
            return "free provider requests are disabled"

        if requests >= self.free_cap:
            return f"free daily cap ({self.free_cap}) reached"

        return None

    if not self.paid_approved:
        return "paid provider not approved"

    limit = self.daily_limit

    if limit <= 0:
        return "daily limit is $0"

    if limit > self.max_budget:
        return "configured budget exceeds maximum allowed budget"

    spent = self.paid_spent_today(paid_names)

    if spent >= limit:
        return "daily spending limit reached"

    return None
