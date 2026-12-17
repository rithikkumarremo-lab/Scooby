"""Multi-AI providers with ordered fallback.

Providers speak either the OpenAI chat format (OpenAI, Gemini, DeepSeek, Grok)
or Anthropic's Messages API. A provider is only used when its API key is set.
Model names are defaults: override with <NAME>_MODEL env vars when they change.
Amazon Bedrock needs AWS request signing and is not implemented yet.
"""
from __future__ import annotations

import asyncio
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Protocol

from .guard import CostGuard


class ProviderError(Exception):
    pass


class NoProviderError(Exception):
    def __init__(self, reasons: dict[str, str]) -> None:
        self.reasons = reasons
        super().__init__("; ".join(f"{k}: {v}" for k, v in reasons.items()) or "no providers configured")

    @property
    def needs_approval(self) -> list[str]:
        return [k for k, v in self.reasons.items() if "not approved" in v or "limit" in v]


@dataclass
class Result:
    text: str
    tokens_in: int
    tokens_out: int


class Provider(Protocol):
    name: str
    free: bool
    price_in: float   # USD per million tokens
    price_out: float

    @property
    def configured(self) -> bool: ...
    async def complete(self, messages: list[dict]) -> Result: ...


def _post(url: str, headers: dict, payload: dict, timeout: float = 60) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise ProviderError(f"HTTP {e.code}: {e.read()[:200].decode('utf-8', 'replace')}") from None
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        raise ProviderError(f"{type(e).__name__}") from None


@dataclass
class HttpProvider:
    name: str
    kind: str                # "openai" | "anthropic"
    base: str
    key_env: str
    model: str
    free: bool = False
    price_in: float = 3.0    # deliberately pessimistic defaults; override per provider
    price_out: float = 15.0
    max_tokens: int = 1024
    _env: dict = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        up = self.name.upper()
        self.model = os.environ.get(f"{up}_MODEL", self.model)
        self.price_in = float(os.environ.get(f"{up}_PRICE_IN", self.price_in))
        self.price_out = float(os.environ.get(f"{up}_PRICE_OUT", self.price_out))

    @property
    def configured(self) -> bool:
        return bool(os.environ.get(self.key_env))

    async def complete(self, messages: list[dict]) -> Result:
        key = os.environ.get(self.key_env, "")
        if not key:
            raise ProviderError("no API key")
        data = await asyncio.to_thread(self._call, key, messages)
        return data

    def _call(self, key: str, messages: list[dict]) -> Result:
        if self.kind == "anthropic":
            system = "\n".join(m["content"] for m in messages if m["role"] == "system")
            chat = [m for m in messages if m["role"] != "system"]
            body = {"model": self.model, "max_tokens": self.max_tokens, "messages": chat}
            if system:
                body["system"] = system
            d = _post(self.base, {"x-api-key": key, "anthropic-version": "2023-06-01"}, body)
            try:
                text = "".join(b.get("text", "") for b in d["content"])
                u = d.get("usage", {})
                return Result(text, u.get("input_tokens", 0), u.get("output_tokens", 0))
            except (KeyError, TypeError):
                raise ProviderError("unexpected response shape") from None
        body = {"model": self.model, "messages": messages, "max_tokens": self.max_tokens}
        d = _post(self.base.rstrip("/") + "/chat/completions", {"Authorization": f"Bearer {key}"}, body)
        try:
            text = d["choices"][0]["message"]["content"] or ""
            u = d.get("usage", {})
            return Result(text, u.get("prompt_tokens", 0), u.get("completion_tokens", 0))
        except (KeyError, IndexError, TypeError):
            raise ProviderError("unexpected response shape") from None


def default_providers() -> dict[str, HttpProvider]:
    return {p.name: p for p in [
        # Gemini has a free tier (treated as free; if you enable billing on the key it is not).
        HttpProvider("gemini", "openai", "https://generativelanguage.googleapis.com/v1beta/openai",
                     "GEMINI_API_KEY", "gemini-2.5-flash", free=True),
        HttpProvider("deepseek", "openai", "https://api.deepseek.com", "DEEPSEEK_API_KEY", "deepseek-chat"),
        HttpProvider("grok", "openai", "https://api.x.ai/v1", "XAI_API_KEY", "grok-3-mini"),
        HttpProvider("openai", "openai", "https://api.openai.com/v1", "OPENAI_API_KEY", "gpt-4o-mini"),
        HttpProvider("claude", "anthropic", "https://api.anthropic.com/v1/messages",
                     "ANTHROPIC_API_KEY", "claude-haiku-5-5"),
    ]}


class Router:
    def __init__(self, providers: dict, guard: CostGuard, order: tuple[str, ...]) -> None:
        self.providers, self.guard, self.order = providers, guard, order

    def _paid_names(self) -> set[str]:
        return {n for n, p in self.providers.items() if not p.free}

    def status(self) -> list[dict]:
        used = self.guard.store.usage_today()
        out = []
        for n in self.order:
            p = self.providers.get(n)
            if not p:
                continue
            u = used.get(n, {})
            out.append({
                "name": n, "model": getattr(p, "model", ""), "free": p.free,
                "configured": p.configured,
                "blocked": self.guard.check(n, p.free, self._paid_names()) if p.configured else "no API key",
                "requests_today": u.get("requests", 0), "cost_today_usd": round(u.get("cost_usd", 0), 6),
            })
        return out

    async def complete(self, messages: list[dict], preferred: str | None = None) -> tuple[str, str]:
        names = list(self.order)
        if preferred in names:
            names.remove(preferred)
            names.insert(0, preferred)
        reasons: dict[str, str] = {}
        paid = self._paid_names()
        for n in names:
            p = self.providers.get(n)
            if p is None:
                continue
            if not p.configured:
                continue  # silently skip providers without keys
            why = self.guard.check(n, p.free, paid)
            if why:
                reasons[n] = why
                continue
            try:
                r = await p.complete(messages)
            except ProviderError as e:
                reasons[n] = f"failed ({e})"
                continue
            tin = r.tokens_in or sum(len(m["content"]) for m in messages) // 4
            tout = r.tokens_out or len(r.text) // 4
            cost = 0.0 if p.free else (tin * p.price_in + tout * p.price_out) / 1e6
            self.guard.store.add_usage(n, tin, tout, cost)
            return r.text, n
        raise NoProviderError(reasons)
