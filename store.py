"""SQLite persistence: messages, tasks, usage, settings.

Data lives in one file. On free hosts with an ephemeral disk it is lost on
restart; point SCOOBY_DB at a persistent volume when you have one.
"""
from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL,
  role TEXT NOT NULL, content TEXT NOT NULL, provider TEXT);
CREATE TABLE IF NOT EXISTS tasks(
  id TEXT PRIMARY KEY, ts REAL NOT NULL, kind TEXT NOT NULL,
  prompt TEXT NOT NULL, status TEXT NOT NULL, result TEXT,
  provider TEXT, error TEXT, preferred TEXT);
CREATE TABLE IF NOT EXISTS usage(
  day TEXT NOT NULL, provider TEXT NOT NULL,
  requests INTEGER NOT NULL DEFAULT 0, tokens_in INTEGER NOT NULL DEFAULT 0,
  tokens_out INTEGER NOT NULL DEFAULT 0, cost_usd REAL NOT NULL DEFAULT 0,
  PRIMARY KEY(day, provider));
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class Store:
    def __init__(self, path: str) -> None:
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(_SCHEMA)
            # Anything unfinished at startup was killed by a restart.
            self._db.execute(
                "UPDATE tasks SET status='failed', error='Interrupted by restart' "
                "WHERE status IN ('queued','running')"
            )
            self._db.commit()

    def _q(self, sql: str, args: tuple = (), *, write: bool = False):
        with self._lock:
            cur = self._db.execute(sql, args)
            rows = cur.fetchall()
            if write:
                self._db.commit()
            return rows

    # messages
    def add_message(self, role: str, content: str, provider: str | None = None) -> None:
        self._q("INSERT INTO messages(ts,role,content,provider) VALUES(?,?,?,?)",
                (time.time(), role, content, provider), write=True)

    def recent_messages(self, n: int) -> list[dict]:
        rows = self._q("SELECT role,content,provider,ts FROM messages ORDER BY id DESC LIMIT ?", (n,))
        return [dict(r) for r in reversed(rows)]

    # tasks
    def create_task(self, kind: str, prompt: str, preferred: str | None) -> str:
        tid = uuid.uuid4().hex[:12]
        self._q("INSERT INTO tasks(id,ts,kind,prompt,status,preferred) VALUES(?,?,?,?,?,?)",
                (tid, time.time(), kind, prompt, "queued", preferred), write=True)
        return tid

    def update_task(self, tid: str, **fields) -> None:
        allowed = {"status", "result", "provider", "error"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(f"bad task fields: {bad}")
        if not fields:
            return
        sets = ", ".join(f"{k}=?" for k in fields)
        self._q(f"UPDATE tasks SET {sets} WHERE id=?", (*fields.values(), tid), write=True)

    def get_task(self, tid: str) -> dict | None:
        rows = self._q("SELECT * FROM tasks WHERE id=?", (tid,))
        return dict(rows[0]) if rows else None

    def list_tasks(self, limit: int = 30) -> list[dict]:
        return [dict(r) for r in self._q("SELECT * FROM tasks ORDER BY ts DESC LIMIT ?", (limit,))]

    # usage
    def add_usage(self, provider: str, tin: int, tout: int, cost: float) -> None:
        self._q(
            "INSERT INTO usage(day,provider,requests,tokens_in,tokens_out,cost_usd) "
            "VALUES(?,?,1,?,?,?) ON CONFLICT(day,provider) DO UPDATE SET "
            "requests=requests+1, tokens_in=tokens_in+excluded.tokens_in, "
            "tokens_out=tokens_out+excluded.tokens_out, cost_usd=cost_usd+excluded.cost_usd",
            (today(), provider, tin, tout, cost), write=True)

    def usage_today(self) -> dict[str, dict]:
        rows = self._q("SELECT * FROM usage WHERE day=?", (today(),))
        return {r["provider"]: dict(r) for r in rows}

    # settings
    def get_setting(self, key: str, default: str = "") -> str:
        rows = self._q("SELECT value FROM settings WHERE key=?", (key,))
        return rows[0]["value"] if rows else default

    def set_setting(self, key: str, value: str) -> None:
        self._q("INSERT INTO settings(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value), write=True)
