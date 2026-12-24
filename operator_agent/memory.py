"""Memory in three scopes, on top of the store.

  prospect  what we know about one person or company (subject = person id or company id).
  work      the business's own open items: commitments made, approvals waited on, forecasts.
  business  what the business has learned: objections heard, answers that worked, lessons.

Every entry carries its source (an event id, a message key or "owner") and its time. Writing a
key again replaces the old entry (the old row keeps a pointer to the new one, so history stays
readable). Forgetting wipes the value and keeps only the fact that something was forgotten.

The do-not-contact list (RULES R1, R2) lives here too. It is never forgotten: it holds only the
person id, which is the least we must keep to honour an opt-out.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .store import Store, _j

SCOPES = ("prospect", "work", "business")


class Memory:
    def __init__(self, store: Store):
        self.s = store

    # -- write -------------------------------------------------------------------------
    def remember(self, scope: str, subject: str, key: str, value: Any, *, source: str, at: str) -> int:
        if scope not in SCOPES:
            raise ValueError(f"unknown memory scope {scope!r}")
        if not source:
            raise ValueError("every memory entry needs a source")
        with self.s.tx():
            cur = self.s.db.execute(
                "INSERT INTO memory(scope,subject,key,value,source,at) VALUES(?,?,?,?,?,?)",
                (scope, subject, key, _j(value), source, at))
            new_id = cur.lastrowid
            self.s.db.execute(
                "UPDATE memory SET replaced_by=? WHERE scope=? AND subject=? AND key=? AND id<>? "
                "AND replaced_by IS NULL AND forgotten_at IS NULL",
                (new_id, scope, subject, key, new_id))
        return new_id

    def append(self, scope: str, subject: str, key: str, item: Any, *, source: str, at: str,
               keep_last: int = 50) -> int:
        """Add an item to a list-valued key (e.g. message history), keeping the last N."""
        cur = self.get(scope, subject, key) or []
        cur = (cur + [item])[-keep_last:]
        return self.remember(scope, subject, key, cur, source=source, at=at)

    def forget(self, scope: str, subject: str, *, at: str, key: str | None = None) -> int:
        sql = ("UPDATE memory SET value=NULL, forgotten_at=? WHERE scope=? AND subject=? AND forgotten_at IS NULL")
        args: list = [at, scope, subject]
        if key:
            sql += " AND key=?"
            args.append(key)
        return self.s.x(sql, args)

    # -- read --------------------------------------------------------------------------
    def get(self, scope: str, subject: str, key: str, default: Any = None) -> Any:
        rows = self.s.q(
            "SELECT value FROM memory WHERE scope=? AND subject=? AND key=? AND replaced_by IS NULL "
            "AND forgotten_at IS NULL ORDER BY id DESC LIMIT 1", (scope, subject, key))
        return json.loads(rows[0]["value"]) if rows else default

    def entry(self, scope: str, subject: str, key: str) -> dict | None:
        rows = self.s.q(
            "SELECT * FROM memory WHERE scope=? AND subject=? AND key=? AND replaced_by IS NULL "
            "AND forgotten_at IS NULL ORDER BY id DESC LIMIT 1", (scope, subject, key))
        if not rows:
            return None
        r = rows[0]
        r["value"] = json.loads(r["value"])
        return r

    def all(self, scope: str, subject: str | None = None) -> dict[str, dict]:
        sql = ("SELECT * FROM memory WHERE scope=? AND replaced_by IS NULL AND forgotten_at IS NULL")
        args: list = [scope]
        if subject is not None:
            sql += " AND subject=?"
            args.append(subject)
        out: dict[str, dict] = {}
        for r in self.s.q(sql + " ORDER BY id", args):
            out.setdefault(r["subject"], {})[r["key"]] = {
                "value": json.loads(r["value"]), "source": r["source"], "at": r["at"]}
        return out

    def subjects(self, scope: str) -> list[str]:
        return [r["subject"] for r in self.s.q(
            "SELECT DISTINCT subject FROM memory WHERE scope=? AND replaced_by IS NULL AND forgotten_at IS NULL "
            "ORDER BY subject", (scope,))]

    # -- do not contact (R1, R2) ---------------------------------------------------------
    def opt_out(self, person_id: str, *, source: str, at: str) -> int:
        """Record the opt-out and cancel every queued or waiting message to the person, in one
        transaction. Returns how many messages were cancelled."""
        with self.s.tx():
            self.s.db.execute("INSERT OR IGNORE INTO dnc(person_id,at,source) VALUES(?,?,?)",
                              (person_id, at, source))
            cur = self.s.db.execute(
                "UPDATE outbox SET status='cancelled', reason='R2: opted out' "
                "WHERE person_id=? AND status IN ('queued','waiting')", (person_id,))
            n = cur.rowcount
            self.s.db.execute(
                "UPDATE approvals SET status='rejected', decided_at=?, decided_by='R2' "
                "WHERE subject=? AND status='pending'", (at, person_id))
        self.remember("prospect", person_id, "status", "opted_out", source=source, at=at)
        return n

    def is_dnc(self, person_id: str) -> bool:
        return bool(self.s.q("SELECT 1 FROM dnc WHERE person_id=?", (person_id,)))

    # -- snapshots (memory/ in the repo) ------------------------------------------------
    def snapshot(self, path: str | Path, *, label: str, at: str) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "label": label,
            "at": at,
            "do_not_contact": [r["person_id"] for r in self.s.q("SELECT person_id FROM dnc ORDER BY person_id")],
            "scopes": {sc: self.all(sc) for sc in SCOPES},
            "forgotten": self.s.q("SELECT scope, subject, key, forgotten_at FROM memory "
                                  "WHERE forgotten_at IS NOT NULL ORDER BY id"),
            "replaced": self.s.q("SELECT COUNT(*) AS n FROM memory WHERE replaced_by IS NOT NULL")[0]["n"],
        }
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        return path
