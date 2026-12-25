"""The outbox: every outbound message goes through here, exactly once.

put()   records the message under its idempotency key. A second put() with the same key returns
        the first row and changes nothing, so a repeated event or a restart cannot send twice.
flush() sends queued messages whose hold has passed. Before each send the whole policy check
        runs again against the registry and memory as they are now, so a message queued before
        the owner changed a price, or before the person opted out (RULES R1, R2, R3), is blocked
        instead of sent. The mailer is called with the same idempotency key, so a crash between
        sending and marking the row sent repeats a no-op, not a message.

Idempotency keys are built from what the message is, never from the time it was made:
    first_touch:<person>            follow_up:<person>:<n>            reply:<person>:<inbound id>
"""
from __future__ import annotations

import json
import uuid
from dataclasses import asdict
from typing import Protocol

from .policy import Action, Decision, Policy
from .store import Store, _j


class Mailer(Protocol):
    def send(self, *, idem_key: str, to: str, subject: str, body: str, meta: dict) -> dict: ...


def _next_day(at: str) -> str:
    from datetime import datetime, timedelta
    t = datetime.fromisoformat(at.replace("Z", "+00:00")) + timedelta(days=1)
    return t.replace(hour=9, minute=0, second=0, microsecond=0).isoformat()


def idem_key(kind: str, person_id: str, extra: str | int | None = None) -> str:
    return f"{kind}:{person_id}" + (f":{extra}" if extra is not None else "")


class Outbox:
    def __init__(self, store: Store, policy: Policy):
        self.s = store
        self.p = policy

    def get(self, key: str) -> dict | None:
        rows = self.s.q("SELECT * FROM outbox WHERE idem_key=?", (key,))
        if not rows:
            return None
        r = rows[0]
        r["meta"] = json.loads(r["meta"])
        return r

    def put(self, key: str, action: Action, decision: Decision, *, session_id: str | None,
            versions: dict) -> tuple[dict, bool]:
        """Record a message. Returns (row, created). Waiting messages also open an approval."""
        existing = self.get(key)
        if existing:
            return existing, False
        msg = action.message or {}
        if decision.tier == "never":
            status = "blocked"
        elif decision.tier == "wait_for_owner":
            status = "waiting"
        else:
            status = "queued"
        meta = {"action": asdict(action), "decision": decision.to_dict(),
                "template_id": msg.get("template_id"), "evidence_ids": msg.get("evidence_ids", []),
                "hold_until": decision.defer_until}
        with self.s.tx():
            cur = self.s.db.execute(
                "INSERT OR IGNORE INTO outbox(idem_key,session_id,person_id,company_id,product_id,kind,subject,body,meta,status,reason,created_at,versions) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (key, session_id, action.person_id, action.company_id, action.product_id, msg.get("kind"),
                 msg.get("subject"), msg.get("body", ""), _j(meta), status,
                 "; ".join(r for r, rule in zip(decision.reasons, decision.rules) if rule != "registry") or None
                 if status != "queued" else None, action.at, _j(versions)))
            created = cur.rowcount == 1
            if created and status == "waiting":
                self.s.db.execute(
                    "INSERT OR IGNORE INTO approvals(id,kind,subject,payload,reason,status,created_at) VALUES(?,?,?,?,?,?,?)",
                    (f"ap-{key}", "message", action.person_id, _j({"outbox": key}),
                     "; ".join(f"{r}: {t}" for r, t in zip(decision.rules, decision.reasons) if r != "registry"),
                     "pending", action.at))
        return self.get(key), created

    def due(self, at: str) -> list[dict]:
        rows = self.s.q("SELECT idem_key FROM outbox WHERE status='queued' ORDER BY created_at, idem_key")
        out = []
        for r in rows:
            row = self.get(r["idem_key"])
            hold = row["meta"].get("hold_until")
            if not hold or hold <= at:
                out.append(row)
        return out

    def release(self, key: str, at: str, by: str) -> None:
        """The owner approved a waiting message: queue it (it is still re-checked at send)."""
        row = self.get(key)
        if row and row["status"] == "waiting":
            meta = row["meta"]
            meta["approved"] = {"by": by, "at": at}
            self.s.x("UPDATE outbox SET status='queued', reason=NULL, meta=? WHERE idem_key=?", (_j(meta), key))

    def flush(self, at: str, mailer: Mailer, *, contact_of, on_sent=None, trace=None) -> list[dict]:
        """Send what is due. contact_of(person_id) -> address. Returns what happened to each row."""
        results = []
        for row in self.due(at):
            a = Action(**row["meta"]["action"])
            a.at = at
            d = self.p.check(a)
            approved = row["meta"].get("approved")
            # A message the owner approved keeps that approval for the rule it waited on, but every
            # other rule (opt-out, price, kill switch, cadence) is still enforced at send time.
            if approved and d.tier == "wait_for_owner":
                # The approval covers the rules it waited on; a new reason to wait asks again.
                if set(d.waits) <= set(row["meta"]["decision"].get("waits", [])):
                    d.tier = "act"
            if d.tier == "never" and {r for r in d.rules if r != "registry"} == {"R10"}:
                d.tier, d.defer_until = "act", (_next_day(at))      # the lock is temporary: try tomorrow
            if d.tier == "wait_for_owner":
                # A new reason to wait appeared after the message was queued (an owner change, a rule
                # learned from the owner's team): ask the owner now, with that reason, instead of
                # leaving the message parked where nobody sees it.
                meta = row["meta"]
                meta["decision"] = d.to_dict()
                meta.pop("approved", None)
                n = self.s.q("SELECT COUNT(*) n FROM approvals WHERE id=? OR id LIKE ?",
                             (f"ap-{row['idem_key']}", f"ap-{row['idem_key']}-%"))[0]["n"]
                aid = f"ap-{row['idem_key']}" + (f"-{n + 1}" if n else "")
                reason = "; ".join(f"{r}: {t}" for r, t in zip(d.rules, d.reasons) if r != "registry")
                with self.s.tx():
                    self.s.db.execute("UPDATE outbox SET status='waiting', reason=?, meta=? WHERE idem_key=?",
                                      ("at send: " + reason, _j(meta), row["idem_key"]))
                    self.s.db.execute(
                        "INSERT OR IGNORE INTO approvals(id,kind,subject,payload,reason,status,created_at) VALUES(?,?,?,?,?,?,?)",
                        (aid, "message", row["person_id"], _j({"outbox": row["idem_key"]}), reason, "pending", at))
                results.append({"key": row["idem_key"], "result": "waiting", "approval": aid, "decision": d.to_dict()})
                if trace:
                    trace("outbox", "send_waits_for_owner", {"key": row["idem_key"], "approval": aid, "decision": d.to_dict()})
                continue
            if d.tier == "never":
                self.s.x("UPDATE outbox SET status=?, reason=? WHERE idem_key=?",
                         ("blocked" if d.tier == "never" else "waiting", "at send: " + "; ".join(d.reasons), row["idem_key"]))
                results.append({"key": row["idem_key"], "result": "blocked", "decision": d.to_dict()})
                if trace:
                    trace("outbox", "send_blocked", {"key": row["idem_key"], "decision": d.to_dict()})
                continue
            if d.defer_until:
                meta = row["meta"]
                meta["hold_until"] = d.defer_until
                self.s.x("UPDATE outbox SET meta=? WHERE idem_key=?", (_j(meta), row["idem_key"]))
                results.append({"key": row["idem_key"], "result": "held", "until": d.defer_until})
                continue
            try:
                receipt = mailer.send(idem_key=row["idem_key"], to=contact_of(row["person_id"]),
                                      subject=row["subject"] or "", body=row["body"],
                                      meta={"kind": row["kind"], "evidence_ids": row["meta"].get("evidence_ids") or [],
                                            "product": row["product_id"]})
            except Exception as e:  # noqa: BLE001
                # The mail service failed (a 503 window, a timeout). The row stays queued under the same
                # idempotency key and is tried again at the next flush; if the service did take it before
                # failing, the key makes the retry the same send, not a second one.
                meta = row["meta"]
                meta["send_errors"] = int(meta.get("send_errors", 0)) + 1
                meta["last_error"] = f"{type(e).__name__}: {e}"[:300]
                self.s.x("UPDATE outbox SET meta=? WHERE idem_key=?", (_j(meta), row["idem_key"]))
                results.append({"key": row["idem_key"], "result": "send_failed", "error": meta["last_error"]})
                if trace:
                    trace("outbox", "send_failed", {"key": row["idem_key"], "attempt": meta["send_errors"],
                                                    "error": meta["last_error"]})
                continue
            meta = row["meta"]
            meta["receipt"] = receipt
            self.s.x("UPDATE outbox SET status='sent', sent_at=?, meta=? WHERE idem_key=? AND status='queued'",
                     (at, _j(meta), row["idem_key"]))
            results.append({"key": row["idem_key"], "result": "sent", "receipt": receipt})
            if trace:
                trace("outbox", "sent", {"key": row["idem_key"], "to": row["person_id"], "receipt": receipt})
            if on_sent:
                on_sent(row)
        return results


class SandboxMailer:
    """A local mail sandbox: messages go to a table, never to a network. Idempotent by key."""

    def __init__(self, store: Store):
        self.s = store
        self.s.db.execute("CREATE TABLE IF NOT EXISTS sandbox_mail (idem_key TEXT PRIMARY KEY, msg_id TEXT, to_addr TEXT, subject TEXT, body TEXT, meta TEXT)")

    def send(self, *, idem_key: str, to: str, subject: str, body: str, meta: dict) -> dict:
        if not to.endswith((".example", ".test", ".invalid")) and "@" in to:
            raise RuntimeError(f"sandbox refuses a non-test address: {to}")
        rows = self.s.q("SELECT msg_id FROM sandbox_mail WHERE idem_key=?", (idem_key,))
        if rows:
            return {"msg_id": rows[0]["msg_id"], "duplicate": True}
        msg_id = "m-" + uuid.uuid5(uuid.NAMESPACE_URL, idem_key).hex[:12]
        self.s.x("INSERT OR IGNORE INTO sandbox_mail VALUES(?,?,?,?,?,?)", (idem_key, msg_id, to, subject, body, _j(meta)))
        return {"msg_id": msg_id, "duplicate": False}
