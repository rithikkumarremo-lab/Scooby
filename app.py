"""SCOOBY cloud backend (Starlette ASGI app: REST + WebSocket + static iPhone UI)."""
from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

import config
from guard import CostGuard
from providers import NoProviderError, Router, default_providers
from store import Store

SYSTEM_PROMPT = ("You are SCOOBY, a concise, helpful personal assistant used mainly from an iPhone. "
                 "Keep answers short unless asked for detail.")
MAX_TEXT = 4000
ROOT = Path(__file__).resolve().parent
# Only these files are public. Never serve the folder itself: it holds the source and the database.
PUBLIC = {"index.html", "app.js", "style.css", "manifest.json", "sw.js",
          "apple-touch-icon.png", "icon-192.png", "icon-512.png"}


class Hub:
    """Fan-out of live events to connected WebSocket clients."""

    def __init__(self) -> None:
        self.subs: set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        self.subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self.subs.discard(q)

    def publish(self, event: dict) -> None:
        for q in list(self.subs):
            with contextlib.suppress(asyncio.QueueFull):
                q.put_nowait(event)


def create_app(settings: config.Settings | None = None, providers: dict | None = None) -> Starlette:
    s = settings or config.load()
    store = Store(s.db_path)
    guard = CostGuard(store, s.free_daily_cap, s.max_budget_usd)
    router = Router(providers if providers is not None else default_providers(), guard, s.order)
    hub = Hub()
    queue: asyncio.Queue = asyncio.Queue(maxsize=50)

    def authed(token: str | None) -> bool:
        return bool(token) and hmac.compare_digest(token.encode(), s.token.encode())

    def guarded(handler):
        async def wrapper(request: Request):
            h = request.headers.get("authorization", "")
            if not (h.startswith("Bearer ") and authed(h[7:])):
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            return await handler(request)
        return wrapper

    async def _json(request: Request) -> dict:
        try:
            body = await request.json()
        except (json.JSONDecodeError, ValueError):
            return {}
        return body if isinstance(body, dict) else {}

    # ---- task worker ---------------------------------------------------
    def task_event(tid: str) -> None:
        t = store.get_task(tid)
        if t:
            hub.publish({"type": "task", "task": t})

    async def run_task(tid: str) -> None:
        t = store.get_task(tid)
        if not t:
            return
        store.update_task(tid, status="running")
        task_event(tid)
        msgs = [{"role": "system", "content": SYSTEM_PROMPT}] + [
            {"role": m["role"], "content": m["content"]} for m in store.recent_messages(s.context_messages)]
        try:
            text, provider = await router.complete(msgs, t["preferred"])
            store.add_message("assistant", text, provider)
            store.update_task(tid, status="done", result=text, provider=provider)
        except NoProviderError as e:
            msg = str(e) if e.reasons else "No AI provider has an API key set yet."
            store.update_task(tid, status="failed", error=msg)
            if e.needs_approval:
                hub.publish({"type": "notice", "text": "Free providers are unavailable. Paid ones "
                             f"({', '.join(e.needs_approval)}) need your approval in Budget."})
        except Exception as e:  # keep the worker alive whatever happens
            store.update_task(tid, status="failed", error=f"{type(e).__name__}")
        task_event(tid)

    async def worker() -> None:
        while True:
            tid = await queue.get()
            try:
                await run_task(tid)
            finally:
                queue.task_done()

    @contextlib.asynccontextmanager
    async def lifespan(app):
        w = asyncio.create_task(worker())
        try:
            yield
        finally:
            w.cancel()

    # ---- routes --------------------------------------------------------
    async def health(_: Request):
        return JSONResponse({"ok": True})

    async def static(request: Request):
        name = request.path_params.get("name", "index.html")
        if name not in PUBLIC:
            return JSONResponse({"error": "not found"}, status_code=404)
        return FileResponse(ROOT / name)

    async def chat(request: Request):
        body = await _json(request)
        text = body.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
            return JSONResponse({"error": f"text must be 1-{MAX_TEXT} characters"}, status_code=400)
        preferred = body.get("provider")
        if preferred is not None and preferred not in s.order:
            return JSONResponse({"error": "unknown provider"}, status_code=400)
        if queue.full():
            return JSONResponse({"error": "too many queued tasks"}, status_code=429)
        store.add_message("user", text.strip())
        tid = store.create_task("chat", text.strip(), preferred)
        queue.put_nowait(tid)
        task_event(tid)
        return JSONResponse({"task_id": tid}, status_code=202)

    async def tasks(request: Request):
        return JSONResponse({"tasks": store.list_tasks()})

    async def task_get(request: Request):
        t = store.get_task(request.path_params["tid"])
        return JSONResponse(t, status_code=200) if t else JSONResponse({"error": "not found"}, status_code=404)

    async def messages(request: Request):
        return JSONResponse({"messages": store.recent_messages(100)})

    async def providers_status(request: Request):
        return JSONResponse({
            "providers": router.status(),
            "budget": {"paid_approved": guard.paid_approved, "daily_usd_limit": guard.daily_limit,
                       "max_usd_limit": s.max_budget_usd,
                       "spent_today_usd": round(guard.paid_spent_today(router._paid_names()), 6)},
        })

    async def budget(request: Request):
        body = await _json(request)
        approve, limit = body.get("approve_paid"), body.get("daily_usd_limit")
        if not isinstance(approve, bool) or isinstance(limit, bool) or not isinstance(limit, (int, float)):
            return JSONResponse({"error": "approve_paid (bool) and daily_usd_limit (number) required"}, status_code=400)
        try:
            guard.set_budget(approve, float(limit))
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        return await providers_status(request)

    async def ws_endpoint(ws: WebSocket):
        await ws.accept()
        try:
            first = await asyncio.wait_for(ws.receive_json(), 10)
        except Exception:
            await ws.close(code=1008)
            return
        if not isinstance(first, dict) or not authed(first.get("token")):
            await ws.close(code=1008)
            return
        q = hub.subscribe()
        await ws.send_json({"type": "ready"})

        async def pump() -> None:
            while True:
                await ws.send_json(await q.get())

        pt = asyncio.create_task(pump())
        try:
            while True:
                await ws.receive_text()
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            pt.cancel()
            hub.unsubscribe(q)

    routes = [
        Route("/health", health),
        Route("/api/chat", guarded(chat), methods=["POST"]),
        Route("/api/tasks", guarded(tasks)),
        Route("/api/tasks/{tid}", guarded(task_get)),
        Route("/api/messages", guarded(messages)),
        Route("/api/providers", guarded(providers_status)),
        Route("/api/budget", guarded(budget), methods=["POST"]),
        WebSocketRoute("/ws", ws_endpoint),
        Route("/", static),
        Route("/{name}", static),
    ]
    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.store, app.state.guard, app.state.router = store, guard, router
    return app


def app_factory() -> Starlette:  # uvicorn app:app_factory --factory
    return create_app()
