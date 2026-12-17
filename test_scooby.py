import asyncio, json, os, socket, threading, time, urllib.request, urllib.error
import pytest, uvicorn
from scooby import config
from scooby.app import create_app
from scooby.guard import CostGuard
from scooby.providers import NoProviderError, ProviderError, Result, Router
from scooby.store import Store

TOKEN = "t" * 32


class Fake:
    def __init__(self, name, free, fail=False, configured=True):
        self.name, self.free, self.fail, self._c = name, free, fail, configured
        self.price_in = self.price_out = 1000.0  # $1000 per 1M tokens -> easy to hit limits
        self.model, self.calls = "m", 0
    @property
    def configured(self): return self._c
    async def complete(self, messages):
        self.calls += 1
        if self.fail: raise ProviderError("boom")
        return Result(f"hi from {self.name}", 1000, 1000)


def mk(tmp_path, providers, order=None, cap=2):
    st = Store(str(tmp_path / "t.db"))
    g = CostGuard(st, cap, 20)
    return Router(providers, g, tuple(order or providers)), g, st


def run(c): return asyncio.run(c)


def test_free_first_and_fallback(tmp_path):
    a, b = Fake("a", True, fail=True), Fake("b", True)
    r, _, _ = mk(tmp_path, {"a": a, "b": b})
    text, who = run(r.complete([{"role": "user", "content": "x"}]))
    assert who == "b" and a.calls == 1


def test_paid_blocked_until_approved_and_limit_enforced(tmp_path):
    p = Fake("p", False)
    r, g, _ = mk(tmp_path, {"p": p})
    with pytest.raises(NoProviderError) as e:
        run(r.complete([{"role": "user", "content": "x"}]))
    assert p.calls == 0 and e.value.needs_approval == ["p"]
    g.set_budget(True, 0)                     # approved but $0 limit: still blocked
    with pytest.raises(NoProviderError): run(r.complete([{"role": "user", "content": "x"}]))
    g.set_budget(True, 1)                     # one call costs ~$2, limit $1
    assert run(r.complete([{"role": "user", "content": "x"}]))[1] == "p"
    with pytest.raises(NoProviderError) as e:  # now over the limit
        run(r.complete([{"role": "user", "content": "x"}]))
    assert p.calls == 1 and "limit" in e.value.reasons["p"]


def test_free_cap_then_paid_needs_approval(tmp_path):
    f, p = Fake("f", True), Fake("p", False)
    r, g, _ = mk(tmp_path, {"f": f, "p": p}, cap=2)
    m = [{"role": "user", "content": "x"}]
    run(r.complete(m)); run(r.complete(m))
    with pytest.raises(NoProviderError) as e: run(r.complete(m))
    assert p.calls == 0 and "p" in e.value.needs_approval


def test_budget_ceiling_and_unconfigured_skipped(tmp_path):
    r, g, _ = mk(tmp_path, {"a": Fake("a", True, configured=False)})
    with pytest.raises(ValueError): g.set_budget(True, 999)
    with pytest.raises(NoProviderError) as e: run(r.complete([{"role": "user", "content": "x"}]))
    assert e.value.reasons == {}


def test_restart_marks_unfinished_tasks_failed(tmp_path):
    st = Store(str(tmp_path / "t.db")); tid = st.create_task("chat", "x", None)
    st2 = Store(str(tmp_path / "t.db"))
    assert st2.get_task(tid)["status"] == "failed"


# ---- live HTTP ---------------------------------------------------------
@pytest.fixture
def server(tmp_path):
    s = config.Settings(TOKEN, str(tmp_path / "s.db"), ("f", "p"), 50, 10, 20.0)
    app = create_app(s, {"f": Fake("f", True), "p": Fake("p", False)})
    with socket.socket() as so: so.bind(("127.0.0.1", 0)); port = so.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    th = threading.Thread(target=srv.run, daemon=True); th.start()
    for _ in range(100):
        try: urllib.request.urlopen(f"http://127.0.0.1:{port}/health"); break
        except Exception: time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True; th.join(5)


def call(base, path, body=None, token=TOKEN):
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"} if token else {})
    try:
        with urllib.request.urlopen(req) as r: return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read() or b"{}")


def test_http_flow(server):
    assert call(server, "/api/messages", token=None)[0] == 401
    assert call(server, "/api/messages", token="wrong" * 8)[0] == 401
    assert call(server, "/api/chat", {"text": ""})[0] == 400
    assert call(server, "/api/chat", {"text": "x", "provider": "nope"})[0] == 400
    code, d = call(server, "/api/chat", {"text": "hello"}); assert code == 202
    for _ in range(100):
        t = call(server, "/api/tasks/" + d["task_id"])[1]
        if t["status"] in ("done", "failed"): break
        time.sleep(0.05)
    assert t["status"] == "done" and t["provider"] == "f"
    msgs = call(server, "/api/messages")[1]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    code, p = call(server, "/api/providers"); assert code == 200 and p["budget"]["paid_approved"] is False
    assert call(server, "/api/budget", {"approve_paid": "yes", "daily_usd_limit": 1})[0] == 400
    assert call(server, "/api/budget", {"approve_paid": True, "daily_usd_limit": 500})[0] == 400
    assert call(server, "/api/budget", {"approve_paid": True, "daily_usd_limit": 2})[0] == 200


def test_static_ui_served(server):
    with urllib.request.urlopen(server + "/") as r: assert b"SCOOBY" in r.read()
    with urllib.request.urlopen(server + "/manifest.json") as r: assert json.loads(r.read())["short_name"] == "SCOOBY"


def test_refuses_weak_token(monkeypatch):
    monkeypatch.setenv("SCOOBY_TOKEN", "short")
    with pytest.raises(SystemExit): config.load()
