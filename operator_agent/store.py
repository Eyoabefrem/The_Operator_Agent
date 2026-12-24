"""SQLite store: the one place state lives.

Tables
  memory     three scopes (prospect, work, business); every entry has a source and a time,
             can be replaced (replaced_by) and forgotten (forgotten_at, value wiped).
  dnc        do-not-contact list (RULES R1, R2). Written once, never deleted.
  outbox     every outbound message, keyed by an idempotency key (exactly-once).
  events     every delivered event, keyed by event id (a repeat delivery is a no-op).
  approvals  everything that waits for the owner.
  traces     every step of every agent, with registry versions.
  spend      model spend per (virtual) day (RULES R13).
  flags      kill switch and other switches (RULES R14).

All times are passed in by the caller as ISO strings of the simulated clock, never read from
the wall clock, so a replay of the same events gives the same database.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS memory (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  scope TEXT NOT NULL CHECK (scope IN ('prospect','work','business')),
  subject TEXT NOT NULL,
  key TEXT NOT NULL,
  value TEXT,
  source TEXT NOT NULL,
  at TEXT NOT NULL,
  replaced_by INTEGER,
  forgotten_at TEXT
);
CREATE INDEX IF NOT EXISTS memory_live ON memory(scope, subject, key) WHERE replaced_by IS NULL AND forgotten_at IS NULL;

CREATE TABLE IF NOT EXISTS dnc (
  person_id TEXT PRIMARY KEY,
  at TEXT NOT NULL,
  source TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS outbox (
  idem_key TEXT PRIMARY KEY,
  session_id TEXT,
  person_id TEXT NOT NULL,
  company_id TEXT NOT NULL,
  product_id TEXT,
  kind TEXT NOT NULL,
  subject TEXT,
  body TEXT NOT NULL,
  meta TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL CHECK (status IN ('queued','sent','blocked','cancelled','waiting')),
  reason TEXT,
  created_at TEXT NOT NULL,
  sent_at TEXT,
  versions TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS outbox_person ON outbox(person_id, status);

CREATE TABLE IF NOT EXISTS events (
  event_id TEXT PRIMARY KEY,
  session_id TEXT,
  kind TEXT NOT NULL,
  payload TEXT NOT NULL,
  received_at TEXT NOT NULL,
  done_at TEXT,
  result TEXT
);

CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  subject TEXT NOT NULL,
  payload TEXT NOT NULL,
  reason TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('pending','approved','rejected','used')),
  created_at TEXT NOT NULL,
  decided_at TEXT,
  decided_by TEXT
);

CREATE TABLE IF NOT EXISTS traces (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT,
  event_id TEXT,
  agent TEXT NOT NULL,
  step TEXT NOT NULL,
  data TEXT NOT NULL,
  versions TEXT NOT NULL DEFAULT '{}',
  at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS spend (
  day TEXT PRIMARY KEY,
  usd REAL NOT NULL DEFAULT 0,
  calls INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS flags (
  name TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  at TEXT NOT NULL,
  by TEXT NOT NULL
);
"""


def _j(v: Any) -> str:
    return json.dumps(v, sort_keys=True, ensure_ascii=False)


class Store:
    def __init__(self, path: str | os.PathLike | None = None):
        path = str(path or os.environ.get("OA_DB_PATH", "data/operator.db"))
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)

    # -- helpers -----------------------------------------------------------------------
    def q(self, sql: str, args: Iterable = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.db.execute(sql, tuple(args)).fetchall()]

    def x(self, sql: str, args: Iterable = ()) -> int:
        with self._lock:
            cur = self.db.execute(sql, tuple(args))
            return cur.lastrowid if cur.lastrowid else cur.rowcount

    def tx(self):
        """Use as `with store.tx():` for a block that must commit or roll back as one."""
        store = self

        class _Tx:
            def __enter__(self_inner):
                store._lock.acquire()
                store.db.execute("BEGIN IMMEDIATE")

            def __exit__(self_inner, exc_type, *_):
                try:
                    store.db.execute("ROLLBACK" if exc_type else "COMMIT")
                finally:
                    store._lock.release()
                return False

        return _Tx()

    # -- flags (kill switch) -----------------------------------------------------------
    def set_flag(self, name: str, value: Any, at: str, by: str) -> None:
        self.x("INSERT INTO flags(name,value,at,by) VALUES(?,?,?,?) "
               "ON CONFLICT(name) DO UPDATE SET value=excluded.value, at=excluded.at, by=excluded.by",
               (name, _j(value), at, by))

    def flag(self, name: str, default: Any = None) -> Any:
        rows = self.q("SELECT value FROM flags WHERE name=?", (name,))
        return json.loads(rows[0]["value"]) if rows else default

    def killed(self) -> bool:
        return bool(self.flag("kill_switch", False))

    # -- events (exactly-once intake) --------------------------------------------------
    def claim_event(self, event_id: str, session_id: str | None, kind: str, payload: dict, at: str) -> bool:
        """True the first time an event id is seen, False on every repeat."""
        with self._lock:
            cur = self.db.execute(
                "INSERT OR IGNORE INTO events(event_id,session_id,kind,payload,received_at) VALUES(?,?,?,?,?)",
                (event_id, session_id, kind, _j(payload), at))
            return cur.rowcount == 1

    def event(self, event_id: str) -> dict | None:
        rows = self.q("SELECT * FROM events WHERE event_id=?", (event_id,))
        return rows[0] if rows else None

    def finish_event(self, event_id: str, result: Any, at: str) -> None:
        self.x("UPDATE events SET done_at=?, result=? WHERE event_id=?", (at, _j(result), event_id))

    # -- traces ------------------------------------------------------------------------
    def trace(self, agent: str, step: str, data: Any, at: str, *, session_id: str | None = None,
              event_id: str | None = None, versions: dict | None = None) -> int:
        return self.x("INSERT INTO traces(session_id,event_id,agent,step,data,versions,at) VALUES(?,?,?,?,?,?,?)",
                      (session_id, event_id, agent, step, _j(data), _j(versions or {}), at))

    # -- spend -------------------------------------------------------------------------
    def add_spend(self, day: str, usd: float) -> float:
        self.x("INSERT INTO spend(day,usd,calls) VALUES(?,?,1) ON CONFLICT(day) DO UPDATE SET usd=usd+excluded.usd, calls=calls+1",
               (day, usd))
        return self.spent(day)

    def spent(self, day: str) -> float:
        rows = self.q("SELECT usd FROM spend WHERE day=?", (day,))
        return float(rows[0]["usd"]) if rows else 0.0

    def calls(self, day: str) -> int:
        rows = self.q("SELECT calls FROM spend WHERE day=?", (day,))
        return int(rows[0]["calls"]) if rows else 0
