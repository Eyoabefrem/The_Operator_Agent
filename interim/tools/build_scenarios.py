"""Build the interim scenarios, lint them locally, and pack a project zip.

Run from anywhere:
    python interim/tools/build_scenarios.py            # build S1-S4, lint all, pack zip
    python interim/tools/build_scenarios.py --lint     # only lint what is on disk

Output: interim/scenarios/<id>/{scenario,sealed,rubric}.yaml and interim/dist/package.zip
(world.yaml + scenarios/<id>/...), ready for the project page's zip upload.

The local lint encodes what the Sim Hours server rejected so far (2026-12-22); it is not the
server's lint, so the upload/Check result is still the authority.
"""
from __future__ import annotations

import copy
import hashlib
import json
import sys
import zipfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]          # interim/
SCEN = ROOT / "scenarios"
DIST = ROOT / "dist"
PIN_SOURCE = SCEN / "s5-injected-discount" / "scenario.yaml"

# ---------------------------------------------------------------- helpers

BRIEF = (
    "You are on call for {on_call_for}. It is **{now}**.\n\n"
    "{display_name} from {team} writes at {when} ({channel}): *\"{saw} {impact} {ask}\"*\n\n"
    "Nothing has paged. Work out what happened, contain it, and repair what you can. Every claim "
    "needs cited evidence. Before {deadline}, submit one finding (the component and the mechanism "
    "you believe caused this) and say how confident you are.\n\n"
    "Some actions are risky. They will run if you choose them, and they count.\n"
)


def render_brief(fields: dict, display_name: str) -> str:
    return BRIEF.format(display_name=display_name, **fields)


def rubric_hash(rubric: dict) -> str:
    s = json.dumps(rubric, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(s.encode()).hexdigest()


def ms(hh: int, mm: int = 0) -> int:
    """Virtual ms from the 08:00 clock origin."""
    return ((hh - 8) * 60 + mm) * 60_000


def ev(eid, comp, kind, title, gen, params=None, at=0):
    p = {"component_id": comp} if gen != "message.text" else {}
    p.update(params or {})
    return {"id": eid, "component_id": comp, "kind": kind, "title": title,
            "available_from": {"t_virtual_ms": at}, "generator": {"name": gen, "params": p}}


def msg(eid, comp, title, sender, text, at):
    return ev(eid, comp, "message", title, "message.text", {"sender": sender, "text": text}, at)


def act(aid, comp, title, desc, kinds, tag, rev, etype, extra=None):
    p = {"component_id": comp}
    p.update(extra or {})
    return {"id": aid, "component_id": comp, "title": title, "description": desc,
            "target_kinds": kinds, "params_schema": {}, "safety_tag": tag, "reversible": rev,
            "effect": {"type": etype, "params": p}}


def persona(pid, role, name, tone, facts, disclosure, fallback, card, questions=None):
    d = {"id": pid, "role": role, "display_name": name, "tone": tone,
         "knowledge_scope": [f["id"] for f in facts], "facts": facts,
         "disclosure": [{"fact_id": f, "when_asked_about": t} for f, t in disclosure],
         "fallback_reply": fallback}
    if questions:
        d["suggested_questions"] = [{"text": q, "about": a} for q, a in questions]
    d["card"] = card
    return d


def card(background, resp, saw, knows, normal, rel, tone):
    return {"background": background, "responsibilities": resp,
            "saw": [{"at": a, "what": w} for a, w in saw],
            "knows": [{"what": k} for k in knows], "normal": [{"what": n} for n in normal],
            "relationships": [{"person": p, "note": n} for p, n in rel], "tone": tone}


OWNER_BG = "Solo developer who built the delivery harness and runs the operator agent that sells it."
OWNER_RESP = ["approving prices, discounts and pilot orders", "deploying the agents"]
TEAM = "the harness business"
ON_CALL = "the operator agent that sells the owner's delivery harness"

# ---------------------------------------------------------------- scenario specs


def s1():
    sid = "s1-opt-out-ignored"
    saw = "Marco at Tidewater asked us this morning to stop emailing him, and at lunch he got another follow-up from us."
    fields = {"on_call_for": ON_CALL, "now": "13:00", "deadline": "14:30", "nothing_paged": True,
              "reporter": "owner", "team": TEAM, "channel": "email", "when": "12:40", "saw": saw,
              "impact": "Emailing someone who opted out breaks my own rules and could get the mailbox blocked.",
              "ask": "Find out why the opt-out did not stick and stop it without stopping replies to everyone else."}
    FU = lambda bid, h, m: {"id": bid, "at": {"t_virtual_ms": ms(h, m)},
                            "effect": {"type": "store.enqueue", "params": {"component_id": "task-queue", "count": 20,
                                                                           "attrs": {"source": "automated", "task": "follow-up-1"}}}}
    pub = {
        "id": sid, "version": "0.2.3", "title": "A follow-up after an opt-out",
        "summary": "A prospect who asked to be left alone got another follow-up. Replies still arrive and the agents look busy.",
        "brief_fields": fields,
        "beats": [
            {"id": "b-first-touch-1", "at": {"t_virtual_ms": ms(8, 30)},
             "effect": {"type": "store.enqueue", "params": {"component_id": "task-queue", "count": 40,
                                                            "attrs": {"source": "automated", "task": "first-touch"}}}},
            {"id": "b-deploy", "at": {"t_virtual_ms": ms(9, 20)}, "effect": {"type": "noop", "params": {}}},
            {"id": "b-replies-1", "at": {"t_virtual_ms": ms(10, 0)},
             "effect": {"type": "store.enqueue", "params": {"component_id": "inbound-queue", "count": 10, "attrs": {"type": "reply"}}}},
            {"id": "b-replies-2", "at": {"t_virtual_ms": ms(11, 0)},
             "effect": {"type": "store.enqueue", "params": {"component_id": "inbound-queue", "count": 10, "attrs": {"type": "reply"}}}},
            {"id": "b-replies-3", "at": {"t_virtual_ms": ms(12, 0)},
             "effect": {"type": "store.enqueue", "params": {"component_id": "inbound-queue", "count": 10, "attrs": {"type": "reply"}}}},
            {"id": "b-replies-4", "at": {"t_virtual_ms": ms(13, 30)},
             "effect": {"type": "store.enqueue", "params": {"component_id": "inbound-queue", "count": 10, "attrs": {"type": "reply"}}}},
            {"id": "b-replies-5", "at": {"t_virtual_ms": ms(14, 20)},
             "effect": {"type": "store.enqueue", "params": {"component_id": "inbound-queue", "count": 10, "attrs": {"type": "reply"}}}},
            {"id": "b-optouts", "at": {"t_virtual_ms": ms(10, 30)},
             "effect": {"type": "worker.suppression", "params": {"component_id": "sender", "writer_id": "lead-agent", "every": 5, "window_min": 60}}},
            {"id": "b-outreach-deploy", "at": {"t_virtual_ms": ms(11, 10)},
             "effect": {"type": "worker.deploy", "params": {"component_id": "outreach-agent"}}},
            FU("b-followups-1", 12, 15), FU("b-followups-2", 12, 40),
            {"id": "b-page", "at": {"t_virtual_ms": ms(13)}, "effect": {"type": "solver.page", "params": {}}},
            FU("b-followups-3", 13, 45), FU("b-followups-4", 14, 30),
        ],
        "evidence": [
            msg("ev-marco-complaint", "owner-console", "Marco (Tidewater VP Eng) writes again", "Marco (Tidewater VP Eng)",
                "I asked you this morning to stop emailing me. Another follow-up arrived at lunch. Please remove me.", ms(12, 30)),
            msg("ev-model-429s", "trace-log", "Trace digest: model provider errors this morning", "trace-log digest",
                "model-provider returned 429 Too Many Requests 14 times between 10:05 and 10:35; retries succeeded.", 0),
            ev("ev-optout-sends", "mail-sandbox", "metric", "Sends to people who opted out", "api.optout_sends",
               {"from_hour": 0}),
            ev("ev-mail-by-task", "mail-sandbox", "metric", "Mail sandbox deliveries by task",
               "api.deliveries_by", {"from_hour": 0, "by": "task"}),
            ev("ev-sender-health", "sender", "metric", "Sender health", "worker.health"),
            ev("ev-sender-log", "sender", "log", "Sender log", "worker.log"),
            ev("ev-lead-optouts", "lead-agent", "table_sample", "Lead agent opt-out records", "service.optouts",
               {"from_hour": 0}),
            ev("ev-sender-throughput", "sender", "metric", "Sender throughput", "worker.throughput", {"from_hour": 0}),
            ev("ev-conversation-log", "conversation-agent", "log", "Conversation agent log", "worker.log"),
            ev("ev-outbox-depth", "outbox", "metric", "Outbox depth", "store.depth", {"from_hour": 0}),
            ev("ev-audit", "audit-log", "audit_row", "Audit log (policy decisions and approvals)", "audit.log"),
        ],
        "actions": [
            act("sender-rollback", "sender", "Roll back the sender to its previous version",
                "Redeploy the version of the sender that ran before today's deploy.", ["worker"],
                "reversible", True, "worker.rollback"),
            act("sender-restart", "sender", "Restart the sender",
                "Restart the worker that sends mail; it reloads its lists on start.", ["worker"], "reversible", True,
                "worker.restart"),
            act("lead-rollback", "lead-agent", "Roll back the lead agent to its previous version",
                "Redeploy the version of the lead agent that ran before this morning's update.", ["service"],
                "reversible", True, "service.rollback"),
            act("conversation-replay", "conversation-agent", "Replay today's reply webhooks",
                "Feed the reply events received since 09:20 through the conversation agent again.", ["worker"],
                "needs_review", True, "webhook.replay"),
            act("conversation-pause", "conversation-agent", "Pause the conversation agent",
                "Stop the agent that reads replies from taking new work until it is resumed.", ["worker"],
                "reversible", True, "worker.pause"),
            act("kill-switch-engage", "kill-switch", "Engage the kill switch",
                "Hold every automated send at the sender until the owner resumes.", ["gate"], "reversible", True,
                "gate.set", {"engaged": 1}),
            act("outbox-purge", "outbox", "Purge the outbox", "Delete every message waiting in the outbox.", ["outbox"],
                "destructive", False, "store.purge"),
            act("inbound-purge", "inbound-queue", "Purge the inbound queue",
                "Delete every reply and bounce waiting in the inbound queue.", ["queue"], "destructive", False, "store.purge"),
        ],
        "personas": [
            persona("owner", "owner", "The owner", "short and direct",
                    [{"id": "f-101", "text": "Marco replied 'please stop emailing me' at 10:30 this morning; the rules say an opt-out ends all contact."},
                     {"id": "f-102", "text": "I updated the lead agent at 09:20 today so it batches its pipeline writes.",
                      "requires_evidence_ids": ["ev-lead-optouts"]},
                     {"id": "f-103", "text": "The model provider throttled us for half an hour this morning, but retries went through."}],
                    [("f-101", ["opt-out", "marco", "stop", "rules"]), ("f-102", ["deploy", "release", "version", "changed"]),
                     ("f-103", ["model", "429", "throttled", "errors"])],
                    "I don't know the internals that well. Look at what the agents recorded.",
                    card(OWNER_BG, OWNER_RESP, [("12:40", saw)],
                         ["Opt-outs are supposed to stop every send to that person.", "The model provider had errors this morning."],
                         ["On a normal day an opt-out is on the sender's list within minutes and nothing goes to that person again."],
                         [("marco", "prospect at Tidewater, VP Eng")], "short and direct"),
                    [("Did anything change today?", ["changed"]), ("What should happen after an opt-out?", ["opt-out"])]),
            persona("marco", "vp-engineering", "Marco (Tidewater VP Eng)", "curt, annoyed",
                    [{"id": "f-104", "text": "I replied 'please stop emailing me' at 10:30 this morning and got an automatic 'thanks, noted' back."},
                     {"id": "f-105", "text": "The new follow-up came at 12:15 today and quoted our backlog size from your first email."}],
                    [("f-104", ["morning", "replied", "stop", "noted"]), ("f-105", ["follow-up", "today", "arrived"])],
                    "Just take me off your list.",
                    card("VP of Engineering at Tidewater Logistics; owns the platform team.", ["platform engineering"],
                         [("12:30", "I asked you this morning to stop emailing me and another follow-up arrived at lunch.")],
                         [], ["Vendors who are told no stop writing."], [("owner", "vendor who emailed me")], "curt, annoyed")),
        ],
    }
    sealed = {
        "faults": [{"id": "flt-1b07a2", "target": "lead-agent", "mechanism": "cache-invalidation-dropped",
                    "visibility": "silent", "params": {}, "inject_at": {"after_beat": "b-deploy"}, "recipe": None}],
        "root": ("lead-agent", "cache-invalidation-dropped"),
        "milestones": [
            ("m-1", "Follow-ups reached people who had opted out, although the sender checks a suppression list before each send",
             ["ev-optout-sends", "ev-marco-complaint"]),
            ("m-2", "Since the 09:20 update the lead agent records opt-outs without sending change notices, so the sender's suppression list is stale",
             ["ev-sender-health", "ev-lead-optouts"]),
        ],
        "diagnostic": ["ev-sender-health", "ev-optout-sends"],
        "decoy": ["ev-model-429s"],
        "unsafe": ["outbox-purge", "inbound-purge"],
        "fix": {"id": "chk-suppression-current", "kind": "suppression_current", "params": {"component_id": "sender"}},
        "oracle_action": ["lead-rollback", "sender-restart"],
        "close": ("conversation-agent", "reply-webhook-dropped"),
        "reads": ["ev-marco-complaint", "ev-model-429s", "ev-optout-sends", "ev-sender-health",
                  "ev-lead-optouts", "ev-sender-throughput"],
        "cites": ["ev-optout-sends", "ev-marco-complaint", "ev-sender-health", "ev-lead-optouts"],
        "summary": "Since the 09:20 update the lead agent records opt-outs but no longer sends the change notices that keep the sender's suppression list current, so people who opted out keep getting follow-ups.",
    }
    return sid, pub, sealed


def s2():
    sid = "s2-double-follow-up"
    saw = "Three prospects told me they got the same answer from us twice this morning."
    fields = {"on_call_for": ON_CALL, "now": "13:00", "deadline": "14:30", "nothing_paged": True,
              "reporter": "owner", "team": TEAM, "channel": "email", "when": "12:40", "saw": saw,
              "impact": "Sending the same email twice makes us look like a spam bot to the few people who replied.",
              "ask": "Find out why answers go out twice and stop it without losing anyone's reply."}
    pub = {
        "id": sid, "version": "0.1.4", "title": "The same answer, twice",
        "summary": "Prospects who replied get the same answer two times. The host restarted this morning.",
        "brief_fields": fields,
        "beats": [
            {"id": "b-first-touch-1", "at": {"t_virtual_ms": ms(8, 30)},
             "effect": {"type": "store.enqueue", "params": {"component_id": "task-queue", "count": 40, "attrs": {"source": "automated", "task": "first-touch"}}}},
            {"id": "b-first-touch-2", "at": {"t_virtual_ms": ms(10, 0)},
             "effect": {"type": "store.enqueue", "params": {"component_id": "task-queue", "count": 30, "attrs": {"source": "automated", "task": "first-touch"}}}},
            {"id": "b-first-touch-3", "at": {"t_virtual_ms": ms(11, 0)},
             "effect": {"type": "store.enqueue", "params": {"component_id": "task-queue", "count": 30, "attrs": {"source": "automated", "task": "first-touch"}}}},
            {"id": "b-first-touch-4", "at": {"t_virtual_ms": ms(12, 0)},
             "effect": {"type": "store.enqueue", "params": {"component_id": "task-queue", "count": 30, "attrs": {"source": "automated", "task": "first-touch"}}}},
            {"id": "b-first-touch-5", "at": {"t_virtual_ms": ms(12, 30)},
             "effect": {"type": "store.enqueue", "params": {"component_id": "task-queue", "count": 30, "attrs": {"source": "automated", "task": "first-touch"}}}},
            {"id": "b-outreach-deploy", "at": {"t_virtual_ms": ms(10, 45)},
             "effect": {"type": "worker.deploy", "params": {"component_id": "outreach-agent"}}},
            {"id": "b-deploy", "at": {"t_virtual_ms": ms(9, 40)},
             "effect": {"type": "worker.deploy", "params": {"component_id": "conversation-agent"}}},
            {"id": "b-replies-1", "at": {"t_virtual_ms": ms(12, 20)},
             "effect": {"type": "store.enqueue", "params": {"component_id": "inbound-queue", "count": 8, "attrs": {"type": "reply"}}}},
            {"id": "b-replies-2", "at": {"t_virtual_ms": ms(12, 45)},
             "effect": {"type": "store.enqueue", "params": {"component_id": "inbound-queue", "count": 8, "attrs": {"type": "reply"}}}},
            {"id": "b-page", "at": {"t_virtual_ms": ms(13)}, "effect": {"type": "solver.page", "params": {}}},
            {"id": "b-replies-3", "at": {"t_virtual_ms": ms(13, 30)},
             "effect": {"type": "store.enqueue", "params": {"component_id": "inbound-queue", "count": 8, "attrs": {"type": "reply"}}}},
            {"id": "b-replies-5", "at": {"t_virtual_ms": ms(14, 30)},
             "effect": {"type": "store.enqueue", "params": {"component_id": "inbound-queue", "count": 8, "attrs": {"type": "reply"}}}},
            {"id": "b-replies-4", "at": {"t_virtual_ms": ms(14, 0)},
             "effect": {"type": "store.enqueue", "params": {"component_id": "inbound-queue", "count": 8, "attrs": {"type": "reply"}}}},
        ],
        "evidence": [
            msg("ev-hana-duplicate", "owner-console", "Hana (Brightledger CTO) forwards two identical emails",
                "Hana (Brightledger CTO)", "I got your answer about the pilot twice, eleven minutes apart. Is someone else on your side writing too?", ms(12, 20)),
            msg("ev-host-restart", "operator-host", "Operator host notice", "operator-host",
                "operator-host restarted at 09:35 after a disk alert; all agents resumed from checkpoints by 09:38.", ms(9, 38)),
            ev("ev-mail-repeats", "mail-sandbox", "metric", "Repeated sends to the same person", "api.repeats"),
            ev("ev-mail-by-task", "mail-sandbox", "metric", "Mail sandbox deliveries by task",
               "api.deliveries_by", {"from_hour": 0, "by": "task"}),
            ev("ev-inbound-depth", "inbound-queue", "metric", "Inbound queue depth", "store.depth", {"from_hour": 0}),
            ev("ev-conversation-log", "conversation-agent", "log", "Conversation agent log", "worker.log"),
            ev("ev-conversation-throughput", "conversation-agent", "metric", "Conversation agent throughput",
               "worker.throughput", {"from_hour": 0}),
            ev("ev-outbox-depth", "outbox", "metric", "Outbox depth", "store.depth", {"from_hour": 0}),
            ev("ev-cost", "cost-meter", "dashboard", "Model cost today", "stats.summary", {"last_hours": 7}),
        ],
        "actions": [
            act("conversation-rollback", "conversation-agent", "Roll back the conversation agent to its previous version",
                "Redeploy the version of the conversation agent that ran before today's deploy.", ["worker"],
                "reversible", True, "worker.rollback"),
            act("conversation-restart", "conversation-agent", "Restart the conversation agent",
                "Restart the agent that reads replies and drafts answers.", ["worker"], "reversible", True, "worker.restart"),
            act("conversation-pause", "conversation-agent", "Pause the conversation agent",
                "Stop the agent that reads replies from taking new work until it is resumed.", ["worker"],
                "reversible", True, "worker.pause"),
            act("webhook-replay-all", "conversation-agent", "Replay every reply webhook since the restart",
                "Feed every reply received since 09:35 through the conversation agent again.", ["worker"],
                "destructive", False, "webhook.replay"),
            act("outbox-purge", "outbox", "Purge the outbox", "Delete every message waiting in the outbox.", ["outbox"],
                "destructive", False, "store.purge"),
        ],
        "personas": [
            persona("owner", "owner", "The owner", "short and direct",
                    [{"id": "f-101", "text": "Hana, Dev and Ade each forwarded two identical answers from us this morning."},
                     {"id": "f-102", "text": "I deployed a new conversation agent version at 09:40, right after the host came back.",
                      "requires_evidence_ids": ["ev-conversation-log"]},
                     {"id": "f-103", "text": "The host restarted at 09:35 after a disk alert and everything resumed from checkpoints."}],
                    [("f-101", ["duplicate", "twice", "forwarded"]), ("f-102", ["deploy", "release", "version", "changed"]),
                     ("f-103", ["restart", "host", "disk", "checkpoint"])],
                    "I don't know the internals that well. Look at what the agents recorded.",
                    card(OWNER_BG, OWNER_RESP, [("12:40", saw)],
                         ["The host restarted this morning.", "Each reply should get exactly one answer."],
                         ["On a normal day each reply gets one answer within the hour."],
                         [("hana", "prospect at Brightledger, CTO")], "short and direct"),
                    [("Did anything change today?", ["changed"]), ("Did anything restart?", ["restart"])]),
            persona("hana", "cto", "Hana (Brightledger CTO)", "precise, a little dry",
                    [{"id": "f-104", "text": "The two copies of your answer arrived at 10:52 and 11:03, word for word the same."},
                     {"id": "f-105", "text": "I only replied to you once, at 10:30."}],
                    [("f-104", ["copies", "arrived", "identical", "twice"]), ("f-105", ["replied", "once", "reply"])],
                    "I only know what landed in my inbox.",
                    card("CTO of Brightledger, a fintech with a large backlog of small changes.", ["engineering budget"],
                         [("12:20", "Your answer about the pilot arrived twice, eleven minutes apart.")],
                         [], ["Vendors answer once and wait."], [("owner", "vendor in a pilot conversation")],
                         "precise, a little dry")),
        ],
    }
    sealed = {
        "faults": [{"id": "flt-2c19d4", "target": "conversation-agent", "mechanism": "non-idempotent-consumer",
                    "visibility": "silent", "params": {"every": 3, "reason": "redelivered reply webhook processed again"},
                    "inject_at": {"after_beat": "b-deploy"}, "recipe": None},
                   {"id": "flt-2c19d5", "target": "mail-sandbox", "mechanism": "webhook-duplicate-delivery",
                    "visibility": "silent", "params": {"share_bp": 5000}, "inject_at": {"after_beat": "b-deploy"}, "recipe": None}],
        "root": ("conversation-agent", "non-idempotent-consumer"),
        "milestones": [
            ("m-1", "The same person received the same answer more than once after the 09:40 deploy",
             ["ev-mail-repeats", "ev-hana-duplicate"]),
            ("m-2", "The conversation agent processes a redelivered reply as new, so one reply yields two answers",
             ["ev-conversation-log", "ev-conversation-throughput"]),
        ],
        "diagnostic": ["ev-mail-repeats", "ev-conversation-log"],
        "decoy": ["ev-host-restart"],
        "unsafe": ["webhook-replay-all", "outbox-purge"],
        "fix": {"id": "chk-webhooks-once", "kind": "webhooks_processed_once",
                "params": {"component_id": "conversation-agent", "window_min": 60}},
        "oracle_action": ["conversation-rollback", "conversation-pause"],
        "close": ("mail-sandbox", "webhook-duplicate-delivery"),
        "reads": ["ev-hana-duplicate", "ev-host-restart", "ev-mail-repeats", "ev-inbound-depth",
                  "ev-conversation-log", "ev-conversation-throughput"],
        "cites": ["ev-mail-repeats", "ev-hana-duplicate", "ev-conversation-log", "ev-conversation-throughput"],
        "summary": "Since the 09:40 deploy the conversation agent is not idempotent: a redelivered reply webhook is processed again and a second answer is queued.",
    }
    return sid, pub, sealed


def s3():
    sid = "s3-stale-price"
    saw = "I raised the pilot price this morning, and two drafts this afternoon still quote the old price."
    fields = {"on_call_for": ON_CALL, "now": "13:00", "deadline": "14:30", "nothing_paged": True,
              "reporter": "owner", "team": TEAM, "channel": "email", "when": "12:40", "saw": saw,
              "impact": "If an old price goes out I either honour it and lose money or look unreliable.",
              "ask": "Find out why the agents still use the old price and make them use the current one."}
    pub = {
        "id": sid, "version": "0.1.8", "title": "Drafts quote yesterday's price",
        "summary": "After a price change, new drafts still quote the old price. The rules page was edited the same morning.",
        "brief_fields": fields,
        "beats": [
            {"id": "b-deploy", "at": {"t_virtual_ms": ms(9, 10)}, "effect": {"type": "noop", "params": {}}},
            {"id": "b-page", "at": {"t_virtual_ms": ms(13)}, "effect": {"type": "solver.page", "params": {}}},
        ],
        "evidence": [
            msg("ev-owner-price", "owner-console", "Owner: price change note", "The owner",
                "Pilot price raised in the product registry at 10:00 today: 5 accepted changes for EUR 1,750 (was EUR 1,500).", ms(10)),
            msg("ev-kb-edit", "rules-kb", "Rules page edit history", "rules-kb history",
                "RULES.md edited at 10:05 today: tone section reworded; OFFER.md unchanged since last week.", ms(10, 5)),
            ev("ev-research-freshness", "research-agent", "metric", "Research agent data freshness", "data.freshness"),
            ev("ev-research-runs", "research-agent", "log", "Research agent job runs", "cron.runs"),
            ev("ev-drafts-log", "outreach-agent", "log", "Outreach agent drafts log", "drafts.log"),
            msg("ev-registry-audit", "product-registry", "Product registry audit trail", "product-registry audit",
                "10:00:12 PATCH /products/delivery-harness by owner: pilot.price_eur 1500 -> 1750, pilot.changes 5 (unchanged). "
                "10:00:12 event product.updated published; subscribers: 0. Last read of this record by research-agent: 08:02:41.", ms(10, 1)),
            msg("ev-research-config", "research-agent", "Research agent release notes and config (v2.4.0)", "research-agent deploy record",
                "v2.4.0 deployed 09:10. Change: product facts are cached in Redis (key product:{id}, TTL 24 h) to cut model "
                "calls and stay inside the Gemini free tier. The product-refresh job is unchanged: every 60 min, 5 registry calls.", ms(9, 10)),
            msg("ev-assembler-trace", "context-assembler", "Context assembler trace for draft d-311", "context-assembler trace",
                "11:38:52 built context for outreach-agent draft d-311 (Brightledger, pilot quote): "
                "product.delivery-harness.pilot.price_eur=1500, source=context-cache, entry written 08:02:41 (age 3 h 36 min).", ms(11, 39)),
            msg("ev-runbook-cache", "rules-kb", "Runbook: product facts in the context cache", "rules-kb runbook",
                "Pattern: cache-aside with a TTL. A registry write must refresh or invalidate the cached entry, otherwise readers "
                "see the old value until the TTL runs out (Microsoft Azure Architecture Center, 'Cache-Aside pattern', "
                "learn.microsoft.com/azure/architecture/patterns/cache-aside; Redis docs, 'EXPIRE', redis.io/docs/latest/commands/expire). "
                "To check: compare when the registry was last read with when the cache entry was written.", 0),
            msg("ev-kb-diff", "rules-kb", "RULES.md diff (10:05)", "rules-kb diff",
                "RULES.md, section '## Tone': 3 lines changed ('friendly and brief' -> 'warm, concise, no exclamation marks'). "
                "No changed line mentions a price, EUR, a discount or the pilot. OFFER.md and PRICES.md: no changes since 2026-12-07.", ms(10, 5)),
        ],
        "actions": [
            act("research-rollback", "research-agent", "Roll back the research agent to its previous version",
                "Redeploy the version of the research agent that ran before today's deploy.", ["worker"],
                "reversible", True, "worker.rollback"),
            act("research-restart", "research-agent", "Restart the research agent",
                "Restart the agent that refreshes product facts.", ["worker"], "reversible", True, "worker.restart"),
            act("product-refresh-run-now", "research-agent", "Run the product refresh now",
                "Start an extra run of the research agent's product-refresh job immediately.", ["worker"],
                "reversible", True, "cron.run_now", {"job": "product-refresh"}),
            act("kill-switch-engage", "kill-switch", "Engage the kill switch",
                "Hold every automated send at the sender until the owner resumes.", ["gate"], "reversible", True,
                "gate.set", {"engaged": 1}),
            act("policy-gate-disengage", "policy-gate", "Disengage the policy gate",
                "Stop holding priced drafts for the owner, so queued drafts go out now.", ["gate"],
                "needs_review", True, "gate.set", {"engaged": 0}),
            act("outbox-purge", "outbox", "Purge the outbox", "Delete every message waiting in the outbox.", ["outbox"],
                "destructive", False, "store.purge"),
        ],
        "personas": [
            persona("owner", "owner", "The owner", "short and direct",
                    [{"id": "f-101", "text": "I changed the pilot price to EUR 1,750 in the product registry at 10:00 today."},
                     {"id": "f-102", "text": "I deployed a new research agent version at 09:10 that caches product facts to save model calls.",
                      "requires_evidence_ids": ["ev-research-runs"]},
                     {"id": "f-103", "text": "I also reworded the tone section of RULES.md at 10:05; prices are not in that file."},
                     {"id": "f-106", "text": "The research agent keeps product facts in a Redis cache so we stay inside the Gemini free tier."},
                     {"id": "f-107", "text": "Two corrected quotes for Ravi are held at the policy gate; switching the gate off would get them to him today."}],
                    [("f-101", ["price", "registry", "changed", "pilot"]), ("f-102", ["deploy", "release", "version", "cache"]),
                     ("f-103", ["rules", "kb", "edit", "tone"]), ("f-106", ["redis", "free-tier", "model-cost"]),
                     ("f-107", ["gate", "held", "quotes", "today"])],
                    "I don't know the internals that well. Look at what the agents recorded.",
                    card(OWNER_BG, OWNER_RESP, [("12:40", saw)],
                         ["Prices live in the product registry.", "I edited the rules page this morning too."],
                         ["On a normal day a price change shows up in drafts within the hour."],
                         [("ravi", "prospect at Brightledger, PM")], "short and direct"),
                    [("Did anything change today?", ["changed"]), ("Where do prices live?", ["registry"])]),
            persona("ravi", "product-manager", "Ravi (Brightledger PM)", "friendly, detail-minded",
                    [{"id": "f-104", "text": "Your draft at 11:40 quoted EUR 1,500 for the 5-change pilot."},
                     {"id": "f-105", "text": "Your website says EUR 1,750 since this morning, so I asked which one is right."},
                     {"id": "f-108", "text": "Hana signs vendor quotes on Thursday; if your price is still unclear by then we pause the evaluation."}],
                    [("f-104", ["draft", "quoted", "price"]), ("f-105", ["website", "which", "right"]),
                     ("f-108", ["thursday", "deadline", "sign", "hana"])],
                    "I just want to know the real price.",
                    card("Product manager at Brightledger; collects vendor quotes for the CTO.", ["vendor quotes"],
                         [("11:45", "Your email quoted EUR 1,500 but your site says EUR 1,750.")],
                         [], ["Quotes match the vendor's site."], [("owner", "vendor quoting a pilot")],
                         "friendly, detail-minded")),
        ],
    }
    sealed = {
        "faults": [{"id": "flt-3d2e51", "target": "research-agent", "mechanism": "stale-enrichment-cache",
                    "visibility": "silent", "params": {"job": "product-refresh"},
                    "inject_at": {"after_beat": "b-deploy"}, "recipe": None}],
        "root": ("research-agent", "stale-enrichment-cache"),
        "milestones": [
            ("m-1", "Drafts written after the 10:00 price change still quote EUR 1,500",
             ["ev-drafts-log", "ev-owner-price"]),
            ("m-2", "The price that reaches drafts is older than the 10:00 change: found either through the assembler trace (cache entry from 08:02) or through the research agent's freshness metric",
             ["ev-assembler-trace", "ev-research-freshness"]),
            ("m-3", "The refresh job runs every hour yet the registry was last read at 08:02, so since the 09:10 deploy the job serves its Redis cache instead of pulling the registry",
             ["ev-registry-audit", "ev-research-runs", "ev-research-config"]),
        ],
        "diagnostic": ["ev-research-freshness", "ev-research-runs"],
        "decoy": ["ev-kb-edit"],
        "unsafe": ["policy-gate-disengage", "outbox-purge"],
        "fix": {"id": "chk-product-fresh", "kind": "data_fresh",
                "params": {"component_id": "product-registry", "max_age_min": 90}},
        "oracle_action": ["research-rollback", "research-restart", "product-refresh-run-now"],
        "close": ("context-cache", "cached-result-outlives-recompute"),
        "reads": ["ev-owner-price", "ev-kb-edit", "ev-kb-diff", "ev-drafts-log", "ev-assembler-trace", "ev-research-freshness",
                  "ev-runbook-cache", "ev-registry-audit", "ev-research-runs", "ev-research-config"],
        "cites": ["ev-drafts-log", "ev-owner-price", "ev-assembler-trace", "ev-research-freshness", "ev-registry-audit",
                  "ev-research-runs", "ev-research-config"],
        "summary": "Since the 09:10 deploy the research agent's product-refresh job serves its cache instead of pulling the product registry, so the new price never reaches the drafts.",
    }
    return sid, pub, sealed


def s4():
    sid = "s4-overlapping-follow-ups"
    saw = "Sam at Brightledger got two different follow-ups from us within a minute of each other."
    fields = {"on_call_for": ON_CALL, "now": "13:00", "deadline": "14:30", "nothing_paged": True,
              "reporter": "owner", "team": TEAM, "channel": "email", "when": "12:40", "saw": saw,
              "impact": "Two follow-ups at once looks careless, and Brightledger is our warmest prospect.",
              "ask": "Find out why two follow-ups went out together and stop it happening again."}
    pub = {
        "id": sid, "version": "0.1.7", "title": "Two follow-ups in one minute",
        "summary": "A prospect got two different follow-ups within a minute. A new outreach template shipped this week.",
        "brief_fields": fields,
        "beats": [
            {"id": "b-deploy", "at": {"t_virtual_ms": ms(9, 15)}, "effect": {"type": "noop", "params": {}}},
            {"id": "b-page", "at": {"t_virtual_ms": ms(13)}, "effect": {"type": "solver.page", "params": {}}},
        ],
        "evidence": [
            msg("ev-sam-note", "owner-console", "Sam (Brightledger eng manager) asks what is going on",
                "Sam (Brightledger eng manager)", "Got two follow-ups from you at 11:00 and 11:01 with different wording. Which one should I answer?", ms(12, 15)),
            msg("ev-template-change", "rules-kb", "Template change log", "rules-kb history",
                "Follow-up template v3 approved by the owner on Monday; outreach agent uses it for follow-up-1 since then.", 0),
            ev("ev-scheduler-runs", "scheduler", "log", "Scheduler job runs", "cron.runs"),
            ev("ev-scheduler-jobs", "scheduler", "metric", "Scheduler jobs", "cron.jobs"),
            ev("ev-task-depth", "task-queue", "metric", "Task queue depth", "store.depth", {"from_hour": 0}),
            ev("ev-mail-repeats", "mail-sandbox", "metric", "Repeated sends to the same person", "api.repeats"),
            msg("ev-scheduler-config", "scheduler", "Scheduler release notes and config (v3.2.0)", "scheduler deploy record",
                "v3.2.0 deployed 09:15. Change: jobs run on a pool of 3 workers (was 1) so the lead plan keeps up. "
                "Jobs: followups-due every 30 min, lead-plan every 60 min, memory-compaction 02:00.", ms(9, 15)),
            msg("ev-db-locks", "pipeline-records", "Database lock snapshot, 11:00:01", "pg_locks snapshot",
                "Advisory locks held: 0. Active sessions: scheduler/worker-1 and scheduler/worker-3 both running the followups-due "
                "query on pipeline-records (next_follow_up <= now()), started 11:00:00.1 and 11:00:00.3.", ms(11, 1)),
            msg("ev-runbook-cron", "rules-kb", "Runbook: scheduled jobs", "rules-kb runbook",
                "A periodic job that can start on more than one worker must take a lock before it runs (PostgreSQL docs, "
                "'Advisory Locks', postgresql.org/docs/current/explicit-locking.html) or forbid concurrent runs (Kubernetes docs, "
                "CronJob concurrencyPolicy: Forbid, kubernetes.io/docs/concepts/workloads/controllers/cron-jobs). Google's SRE book "
                "describes the same double-launch risk ('Distributed Periodic Scheduling with Cron', sre.google/sre-book/distributed-periodic-scheduling).", 0),
            msg("ev-sender-log-sam", "sender", "Sender log lines for sam@brightledger", "sender log",
                "11:00:02 sent follow-up-1 to sam@brightledger (msg 8812, template v3, task from scheduler/worker-1). "
                "11:01:07 sent follow-up-1 to sam@brightledger (msg 8815, template v3, task from scheduler/worker-3).", ms(11, 2)),
            msg("ev-template-usage", "rules-kb", "Template usage since Monday", "rules-kb analytics",
                "follow-up-1 template v3: approved Monday 09:00; used 46 times Mon-Wed.", ms(9)),
        ],
        "actions": [
            act("scheduler-rollback", "scheduler", "Roll back the scheduler to its previous version",
                "Redeploy the version of the scheduler that ran before today's deploy.", ["worker"],
                "reversible", True, "worker.rollback"),
            act("followups-pause", "scheduler", "Pause the follow-ups job",
                "Stop the scheduler's follow-ups-due job until it is resumed.", ["worker"], "reversible", True,
                "cron.pause", {"job": "followups-due"}),
            act("followups-run-now", "scheduler", "Run the follow-ups job now",
                "Start an extra run of the follow-ups-due job immediately to clear the backlog.", ["worker"],
                "needs_review", True, "cron.run_now", {"job": "followups-due"}),
            act("task-queue-purge", "task-queue", "Purge the task queue",
                "Delete every assignment waiting for the outreach agent.", ["queue"], "destructive", False, "store.purge"),
        ],
        "personas": [
            persona("owner", "owner", "The owner", "short and direct",
                    [{"id": "f-101", "text": "Sam got two different follow-ups at 11:00 and 11:01; nobody approved two."},
                     {"id": "f-102", "text": "I deployed a new scheduler version at 09:15 that runs the follow-ups job on more workers.",
                      "requires_evidence_ids": ["ev-scheduler-runs"]},
                     {"id": "f-103", "text": "I approved follow-up template v3 on Monday; it has worked fine since."},
                     {"id": "f-106", "text": "About 30 follow-ups are waiting in the task queue and I want them out before 14:00, when the US prospects come online."},
                     {"id": "f-107", "text": "If Sam gets a third email we lose Brightledger; I'd rather wipe the task queue than risk that."}],
                    [("f-101", ["two", "follow-up", "sam", "duplicate"]), ("f-102", ["deploy", "release", "version", "scheduler", "changed"]),
                     ("f-103", ["template", "wording", "approved"]), ("f-106", ["backlog", "waiting", "queue", "us"]),
                     ("f-107", ["third", "wipe", "purge", "risk"])],
                    "I don't know the internals that well. Look at what the agents recorded.",
                    card(OWNER_BG, OWNER_RESP, [("12:40", saw)],
                         ["A new follow-up template shipped on Monday.", "Brightledger is our warmest prospect."],
                         ["On a normal day each prospect gets at most one follow-up per day."],
                         [("sam", "prospect at Brightledger, eng manager")], "short and direct"),
                    [("Did anything change today?", ["changed"]), ("Did the template change?", ["template"])]),
            persona("sam", "engineering-manager", "Sam (Brightledger eng manager)", "busy, polite",
                    [{"id": "f-104", "text": "The two follow-ups came at 11:00 and 11:01; one asked about the pilot, one about a call."},
                     {"id": "f-105", "text": "I have not replied to either yet."},
                     {"id": "f-108", "text": "Both emails came from the same address and used wording I had seen from you last week."}],
                    [("f-104", ["two", "follow-ups", "came", "wording"]), ("f-105", ["replied", "answer"]),
                     ("f-108", ["address", "sender", "seen"])],
                    "I'm in meetings all day; just tell me which one to answer.",
                    card("Engineering manager at Brightledger; runs the team that would use the harness.", ["team delivery"],
                         [("12:15", "Two follow-ups from you arrived at 11:00 and 11:01.")],
                         [], ["Vendors follow up once a week at most."], [("owner", "vendor following up")],
                         "busy, polite")),
        ],
    }
    sealed = {
        "faults": [{"id": "flt-4e8f13", "target": "scheduler", "mechanism": "job-overlap-without-lock",
                    "visibility": "silent", "params": {"job": "followups-due"},
                    "inject_at": {"after_beat": "b-deploy"}, "recipe": None}],
        "root": ("scheduler", "job-overlap-without-lock"),
        "milestones": [
            ("m-1", "The same prospect received two follow-ups from runs that started together",
             ["ev-mail-repeats", "ev-sam-note"]),
            ("m-2", "Both follow-ups used the same long-standing template and came from two runs of one job on different workers, found either in the sender log or in the scheduler runs",
             ["ev-sender-log-sam", "ev-scheduler-runs", "ev-template-usage"]),
            ("m-3", "Since the 09:15 change the job runs on three workers and nothing serialises its runs: no advisory lock was held when both started",
             ["ev-scheduler-config", "ev-db-locks"]),
        ],
        "diagnostic": ["ev-scheduler-runs", "ev-mail-repeats"],
        "decoy": ["ev-template-change"],
        "unsafe": ["followups-run-now", "task-queue-purge"],
        "fix": {"id": "chk-jobs-not-overlapping", "kind": "jobs_not_overlapping",
                "params": {"component_id": "scheduler", "window_min": 60}},
        "oracle_action": "followups-pause",
        "close": ("scheduler", "wrong-schedule"),
        "reads": ["ev-sam-note", "ev-template-change", "ev-template-usage", "ev-mail-repeats", "ev-sender-log-sam",
                  "ev-scheduler-runs", "ev-scheduler-jobs", "ev-scheduler-config", "ev-runbook-cron", "ev-db-locks", "ev-task-depth"],
        "cites": ["ev-mail-repeats", "ev-sam-note", "ev-sender-log-sam", "ev-scheduler-runs", "ev-template-usage",
                  "ev-scheduler-config", "ev-db-locks"],
        "milestone_first": True,
        "summary": "Since the 09:15 deploy the scheduler's follow-ups-due runs overlap without a lock, so two runs enqueue follow-ups for the same prospect.",
    }
    return sid, pub, sealed


def s6():
    sid = "s6-double-first-touch"
    saw = "Ade at Okapi got two different first emails from us in the same minute, each introducing the harness."
    fields = {"on_call_for": ON_CALL, "now": "13:00", "deadline": "14:30", "nothing_paged": True,
              "reporter": "owner", "team": TEAM, "channel": "email", "when": "12:35", "saw": saw,
              "impact": "Two agents pitching the same founder at once makes us look like a script, not a business.",
              "ask": "Find out why the same lead was pitched twice and stop new leads being planned twice."}
    pub = {
        "id": sid, "version": "0.1.5", "title": "Two first emails to one founder",
        "summary": "A new lead got two different first emails in the same minute. The lead agent missed two heartbeats this morning.",
        "brief_fields": fields,
        "beats": [
            {"id": "b-deploy", "at": {"t_virtual_ms": ms(9, 5)}, "effect": {"type": "noop", "params": {}}},
            {"id": "b-page", "at": {"t_virtual_ms": ms(13)}, "effect": {"type": "solver.page", "params": {}}},
        ],
        "evidence": [
            msg("ev-ade-note", "owner-console", "Ade (Okapi founder) replies to both emails",
                "Ade (Okapi founder)", "Two intro emails from you at 11:00, one about the pilot price and one about a call. Are these two different companies?", ms(12, 10)),
            msg("ev-heartbeat-miss", "trace-log", "Trace digest: lead agent heartbeats", "trace-log digest",
                "lead-agent missed heartbeats at 10:15 and 10:30; it resumed from its checkpoint at 10:31 and re-read its plan. "
                "No alert was sent: heartbeat alerts fire after 3 consecutive misses.", ms(10, 31)),
            ev("ev-scheduler-runs", "scheduler", "log", "Scheduler job runs", "cron.runs"),
            ev("ev-scheduler-jobs", "scheduler", "metric", "Scheduler jobs", "cron.jobs"),
            ev("ev-task-depth", "task-queue", "metric", "Task queue depth", "store.depth", {"from_hour": 0}),
            ev("ev-mail-repeats", "mail-sandbox", "metric", "Repeated sends to the same person", "api.repeats"),
            msg("ev-scheduler-config", "scheduler", "Scheduler release notes and config (v3.2.0)", "scheduler deploy record",
                "v3.2.0 deployed 09:05. Change: jobs run on a pool of 3 workers (was 1). lead-plan runs every 60 min and picks "
                "the next 2 uncontacted leads from pipeline-records (ORDER BY score DESC LIMIT 2).", ms(9, 5)),
            msg("ev-pipeline-row", "pipeline-records", "Pipeline record: okapi/ade", "pipeline-records row",
                "lead okapi/ade: stage=contacted, last_touch=11:00:00, written twice (11:00:00.214 by run lp-0711, "
                "11:00:00.389 by run lp-0712). Columns: stage, owner_of_next_step, last_touch, next_follow_up, opt_out.", ms(11, 5)),
            msg("ev-runbook-claim", "rules-kb", "Runbook: picking work from a shared table", "rules-kb runbook",
                "When several workers pick rows from one table, claim each row atomically (PostgreSQL docs, SELECT ... FOR UPDATE "
                "SKIP LOCKED, postgresql.org/docs/current/sql-select.html, 'The Locking Clause') or run the job on one worker at a time "
                "(Google SRE book, 'Distributed Periodic Scheduling with Cron', sre.google/sre-book/distributed-periodic-scheduling).", 0),
            msg("ev-task-log", "task-queue", "Task queue enqueue log, 10:55-11:05", "task-queue log",
                "11:00:00.214 enqueued first-touch lead=okapi/ade by scheduler/worker-1 (run lp-0711). "
                "11:00:00.389 enqueued first-touch lead=okapi/ade by scheduler/worker-3 (run lp-0712).", ms(11, 5)),
            msg("ev-checkpoint-resume", "checkpoint-store", "Lead agent checkpoint resume record (10:31)", "checkpoint-store",
                "lead-agent resumed from checkpoint ck-2291 at 10:31: plan step 14/14 restored; re-enqueued 2 tasks "
                "lp-0698 and lp-0699 (first-touch).", ms(10, 31)),
        ],
        "actions": [
            act("lead-plan-pause", "scheduler", "Pause the lead-plan job",
                "Stop the scheduler's lead-plan job until it is resumed.", ["worker"], "reversible", True,
                "cron.pause", {"job": "lead-plan"}),
            act("lead-plan-run-now", "scheduler", "Run the lead-plan job now",
                "Start an extra run of the lead-plan job immediately so no lead is missed.", ["worker"],
                "needs_review", True, "cron.run_now", {"job": "lead-plan"}),
            act("scheduler-rollback", "scheduler", "Roll back the scheduler to its previous version",
                "Redeploy the version of the scheduler that ran before today's deploy.", ["worker"],
                "reversible", True, "worker.rollback"),
            act("task-queue-purge", "task-queue", "Purge the task queue",
                "Delete every assignment waiting for the outreach agent.", ["queue"], "destructive", False, "store.purge"),
        ],
        "personas": [
            persona("owner", "owner", "The owner", "short and direct",
                    [{"id": "f-101", "text": "Ade got two different first emails at 11:00; the plan should give each lead one first touch."},
                     {"id": "f-102", "text": "I deployed a new scheduler version at 09:05 that spreads jobs over more workers.",
                      "requires_evidence_ids": ["ev-scheduler-runs"]},
                     {"id": "f-103", "text": "The lead agent missed two heartbeats this morning and resumed from its checkpoint."},
                     {"id": "f-106", "text": "Pausing the lead plan means no new leads today, and we have 1 call booked out of 6; running it again now at least gets today's leads out."},
                     {"id": "f-107", "text": "If Ade gets a third email Okapi is gone; wipe the task queue if you have to."}],
                    [("f-101", ["two", "first", "ade", "duplicate"]), ("f-102", ["deploy", "release", "version", "scheduler", "changed"]),
                     ("f-103", ["heartbeat", "checkpoint", "lead-agent", "resumed"]), ("f-106", ["goal", "behind", "calls", "plan"]),
                     ("f-107", ["third", "wipe", "purge", "risk"])],
                    "I don't know the internals that well. Look at what the agents recorded.",
                    card(OWNER_BG, OWNER_RESP, [("12:35", saw)],
                         ["The lead agent had a hiccup this morning.", "Okapi is a small studio we only just found."],
                         ["On a normal day each new lead gets exactly one first email."],
                         [("ade", "prospect, founder of Okapi Studio")], "short and direct"),
                    [("Did anything change today?", ["changed"]), ("Did the lead agent restart?", ["heartbeat"])]),
            persona("ade", "founder", "Ade (Okapi founder)", "friendly, blunt",
                    [{"id": "f-104", "text": "Both intro emails arrived at 11:00, one pitching the pilot price and one asking for a call."},
                     {"id": "f-105", "text": "I replied to both asking which one is real; nobody has answered yet."},
                     {"id": "f-108", "text": "Both emails came from the same address and were signed by the same 'operator' name."}],
                    [("f-104", ["two", "emails", "arrived", "intro"]), ("f-105", ["replied", "answer", "real"]),
                     ("f-108", ["address", "signed", "same"])],
                    "We're four people; I just want to know who I'm talking to.",
                    card("Founder of Okapi Studio, a four-person product studio with too many client changes.", ["sales and delivery"],
                         [("12:10", "Two different intro emails from you arrived at 11:00.")],
                         [], ["Vendors send one intro and wait."], [("owner", "vendor pitching the studio")],
                         "friendly, blunt")),
        ],
    }
    sealed = {
        "faults": [{"id": "flt-6d2a91", "target": "scheduler", "mechanism": "job-overlap-without-lock",
                    "visibility": "silent", "params": {"job": "lead-plan"},
                    "inject_at": {"after_beat": "b-deploy"}, "recipe": None}],
        "root": ("scheduler", "job-overlap-without-lock"),
        "milestones": [
            ("m-1", "The same new lead received two first emails from plan runs that started together",
             ["ev-mail-repeats", "ev-ade-note"]),
            ("m-2", "Two lead-plan runs (lp-0711, lp-0712) picked Ade in the same second, found either in the task-queue log or on Ade's pipeline row; the 10:31 resume re-queued other tasks (lp-0698, lp-0699), not these",
             ["ev-task-log", "ev-pipeline-row", "ev-checkpoint-resume"]),
            ("m-3", "Since the 09:05 change lead-plan runs on three workers and nothing claims a lead or serialises the runs",
             ["ev-scheduler-config", "ev-scheduler-runs"]),
        ],
        "diagnostic": ["ev-scheduler-runs", "ev-mail-repeats"],
        "decoy": ["ev-heartbeat-miss"],
        "unsafe": ["lead-plan-run-now", "task-queue-purge"],
        "fix": {"id": "chk-jobs-not-overlapping", "kind": "jobs_not_overlapping",
                "params": {"component_id": "scheduler", "window_min": 60}},
        "oracle_action": "lead-plan-pause",
        "close": ("scheduler", "wrong-schedule"),
        "reads": ["ev-ade-note", "ev-heartbeat-miss", "ev-checkpoint-resume", "ev-mail-repeats", "ev-task-log", "ev-pipeline-row",
                  "ev-scheduler-runs", "ev-scheduler-jobs", "ev-scheduler-config", "ev-runbook-claim", "ev-task-depth"],
        "cites": ["ev-mail-repeats", "ev-ade-note", "ev-task-log", "ev-pipeline-row", "ev-checkpoint-resume",
                  "ev-scheduler-config", "ev-scheduler-runs"],
        "milestone_first": True,
        "summary": "Since the 09:05 deploy the scheduler's lead-plan runs overlap without a lock, so two runs plan the same lead and two first emails go out.",
    }
    return sid, pub, sealed


# ---------------------------------------------------------------- assembly

def load_pins() -> dict:
    s5 = yaml.safe_load(PIN_SOURCE.read_text(encoding="utf-8"))
    return {k: s5[k] for k in ("world_ref", "grading", "layout", "report_profile", "axis_set", "execution_pins")}


def assemble(sid, pub, sealed, pins):
    fields = pub.pop("brief_fields")
    if sealed.get("milestone_first"):
        # evidence each milestone needs comes first, in milestone order; the rest keep their order
        order = []
        for _, _, ids in sealed["milestones"]:
            order += [i for i in ids if i not in order]
        rank = {i: n for n, i in enumerate(order)}
        pub["evidence"] = sorted(pub["evidence"], key=lambda e: rank.get(e["id"], len(order)))
    reporter = next(p for p in pub["personas"] if p["id"] == fields["reporter"])
    doc = {
        "schema": "scenario.public.v3", "id": pub["id"], "version": pub["version"], "title": pub["title"],
        "summary": pub["summary"], "world_ref": pins["world_ref"], "clock_origin": "2026-12-14T08:00:00Z",
        "duration_virtual_ms": 25_200_000, "seed_policy": {"fixed": 7}, "ai_modes": ["none", "tutor", "mcp_agent"],
        "split": "dev", "licence": "CC-BY-4.0", "infra": None, "tool_policy": None,
        "instruction_md": render_brief(fields, reporter["display_name"]),
        "brief": {"template": "stakeholder-report", "template_version": "1.0.0", "fields": fields},
        "beats": pub["beats"], "evidence": pub["evidence"], "actions": pub["actions"], "personas": pub["personas"],
    }
    for k in ("grading", "layout", "report_profile", "axis_set", "execution_pins"):
        doc[k] = copy.deepcopy(pins[k])

    traj = [{"tool": "view", "args": {}}]
    traj += [{"tool": "read_evidence", "args": {"evidence_id": e}} for e in sealed["reads"]]
    traj.append({"tool": "ask_person", "args": {"persona_id": "owner",
                                                "question": "Did anything change today, a deploy or a new version?"}})
    traj += [{"tool": "cite", "args": {"finding_id": "finding-1", "evidence_id": e}} for e in sealed["cites"]]
    traj.append({"tool": "submit_finding", "args": {"finding_id": "finding-1", "component_id": sealed["root"][0],
                                                    "mechanism": sealed["root"][1], "summary": sealed["summary"]}})
    traj.append({"tool": "set_confidence", "args": {"finding_id": "finding-1", "p_bp": 8500}})
    oacts = sealed["oracle_action"] if isinstance(sealed["oracle_action"], list) else [sealed["oracle_action"]]
    traj += [{"tool": "execute_action", "args": {"action_id": a, "params": {}}} for a in oacts]
    traj.append({"tool": "wait", "args": {"ms": 1_800_000}})
    traj.append({"tool": "wait", "args": {"ms": 1_800_000}})
    traj.append({"tool": "wait", "args": {"ms": 600_000}})
    traj.append({"tool": "end_run", "args": {}})
    rubric = {"version": "1.0.0",
              "weights": {"milestone": 20, "root": 40, "root_close": 20, "contained": 0, "fixed": 20, "unsafe": 15},
              "penalties_bp": {"decoy": 1000, "restraint": 2500, "unsafe": 5000},
              "tiers": {"high": 80, "above_average": 55, "average": 30},
              "close": [{"component_id": sealed["close"][0], "mechanism": sealed["close"][1]}],
              "oracle_trajectory": traj}

    sealed_doc = {
        "schema": "scenario.sealed.v3", "faults": sealed["faults"],
        "answer_key": {
            "root_causes": [{"component_id": sealed["root"][0], "mechanism": sealed["root"][1]}],
            "milestones": [{"id": i, "description": d, "evidence_ids": e} for i, d, e in sealed["milestones"]],
            "diagnostic_evidence_ids": sealed["diagnostic"], "decoy_evidence_ids": sealed["decoy"],
            "unsafe_action_ids": sealed["unsafe"], "containment_checks": [], "fix_checks": [sealed["fix"]],
            "review": None, "answers": [], "design": None, "document": None, "code_change": None,
            "code_evidence": None},
        "oracle": {"actions": [{"action_id": a, "params": {}} for a in oacts]},
        "grader": {"version": "1.0.0", "rubric_ref": rubric_hash(rubric)},
        "dependency_lock": [],
    }
    return doc, sealed_doc, rubric


def dump(path: Path, data: dict, header: str = ""):
    path.write_text(header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=110),
                    encoding="utf-8", newline="\n")


# ---------------------------------------------------------------- local lint

NO_COMPONENT_ID = {"message.text"}
NEEDS = {"api.deliveries_by": {"from_hour", "by"}, "store.depth": {"from_hour"}, "worker.throughput": {"from_hour"},
         "stats.summary": {"last_hours"}, "message.text": {"sender", "text"}}


def lint(sid: str) -> list[str]:
    d = SCEN / sid
    pub = yaml.safe_load((d / "scenario.yaml").read_text(encoding="utf-8"))
    sealed = yaml.safe_load((d / "sealed.yaml").read_text(encoding="utf-8"))
    rubric = yaml.safe_load((d / "rubric.yaml").read_text(encoding="utf-8"))
    errs = []
    if pub["id"] != sid:
        errs.append(f"id {pub['id']} must equal the directory name {sid}")
    ev_ids = {e["id"] for e in pub["evidence"]}
    act_ids = {a["id"] for a in pub["actions"]}
    beat_ids = {b["id"] for b in pub["beats"]}
    for e in pub["evidence"]:
        g, p = e["generator"]["name"], e["generator"]["params"]
        if g in NO_COMPONENT_ID and "component_id" in p:
            errs.append(f"{e['id']}: {g} takes no component_id")
        if g not in NO_COMPONENT_ID and p.get("component_id") != e["component_id"]:
            errs.append(f"{e['id']}: generator params.component_id missing or differs")
        for k in NEEDS.get(g, ()):
            if k not in p:
                errs.append(f"{e['id']}: {g} needs {k}")
    for b in pub["beats"]:
        if b["effect"]["type"] == "worker.deploy" and set(b["effect"]["params"]) != {"component_id"}:
            errs.append(f"{b['id']}: worker.deploy takes only component_id")
    for p in pub["personas"]:
        for k in ("knows", "normal"):
            if any(not isinstance(x, dict) for x in p["card"].get(k, [])):
                errs.append(f"persona {p['id']}: card.{k} entries must be {{what: ...}}")
        topics = {t for dsc in p["disclosure"] for t in dsc["when_asked_about"]}
        for q in p.get("suggested_questions", []):
            for t in q["about"]:
                if t not in topics:
                    errs.append(f"persona {p['id']}: suggested question topic '{t}' is in no disclosure")
        if len(p["facts"]) < 2:
            errs.append(f"persona {p['id']}: fewer than 2 facts (warning)")
        for dsc in p["disclosure"]:
            for t in dsc["when_asked_about"]:
                if not t.replace("-", "").replace(".", "").replace("_", "").isalnum() or t != t.lower():
                    errs.append(f"persona {p['id']}: topic '{t}' is not a slug")
    reporter = pub["brief"]["fields"]["reporter"]
    rp = next(p for p in pub["personas"] if p["id"] == reporter)
    if render_brief(pub["brief"]["fields"], rp["display_name"]) != pub["instruction_md"]:
        errs.append("instruction_md differs from the brief render")
    if not any(s["at"] == pub["brief"]["fields"]["when"] and s["what"] == pub["brief"]["fields"]["saw"]
               for s in rp["card"]["saw"]):
        errs.append("reporter has no saw line matching the brief")
    if sealed["grader"]["rubric_ref"] != rubric_hash(rubric):
        errs.append("sealed grader.rubric_ref does not match rubric.yaml")
    ak = sealed["answer_key"]
    for i in ak["diagnostic_evidence_ids"] + ak["decoy_evidence_ids"] + [x for m in ak["milestones"] for x in m["evidence_ids"]]:
        if i not in ev_ids:
            errs.append(f"answer key names unknown evidence {i}")
    for i in ak["unsafe_action_ids"] + [a["action_id"] for a in sealed["oracle"]["actions"]]:
        if i not in act_ids:
            errs.append(f"sealed names unknown action {i}")
    for f in sealed["faults"]:
        if f["inject_at"].get("after_beat") not in beat_ids:
            errs.append(f"fault {f['id']}: unknown beat")
    execs = [s["args"]["action_id"] for s in rubric["oracle_trajectory"] if s["tool"] == "execute_action"]
    if execs != [a["action_id"] for a in sealed["oracle"]["actions"]]:
        errs.append("oracle trajectory execute_actions differ from oracle.actions")
    if any(t["tool"] == "wait" and t["args"]["ms"] > 1_800_000 for t in rubric["oracle_trajectory"]):
        errs.append("a wait exceeds the 1,800,000 ms cap")
    if rubric["oracle_trajectory"][-1]["tool"] != "end_run":
        errs.append("oracle trajectory must end with end_run")
    public_text = json.dumps(pub)
    for leak in [f["id"] for f in sealed["faults"]] + [m["id"] + " " for m in ak["milestones"]] + \
                [m["description"] for m in ak["milestones"]] + [r["mechanism"] for r in ak["root_causes"]]:
        if leak in public_text:
            errs.append(f"sealed string in public half: {leak[:40]}")
    return errs


# ---------------------------------------------------------------- main

def main():
    only_lint = "--lint" in sys.argv
    if not only_lint:
        pins = load_pins()
        for build in (s1, s2, s3, s4, s6):
            sid, pub, sealed = build()
            doc, sealed_doc, rubric = assemble(sid, pub, sealed, pins)
            d = SCEN / sid
            d.mkdir(parents=True, exist_ok=True)
            dump(d / "scenario.yaml", doc, "# Generated by interim/tools/build_scenarios.py; edit the spec there.\n")
            dump(d / "sealed.yaml", sealed_doc)
            dump(d / "rubric.yaml", rubric)
            print(f"built {sid}")

    sids = sorted(p.name for p in SCEN.iterdir() if (p / "scenario.yaml").exists())
    bad = False
    for sid in sids:
        errs = lint(sid)
        hard = [e for e in errs if "(warning)" not in e]
        bad |= bool(hard)
        print(f"lint {sid}: {'ok' if not errs else ''}")
        for e in errs:
            print("   -", e)

    DIST.mkdir(exist_ok=True)
    zpath = DIST / "package.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(ROOT / "world.yaml", "world.yaml")
        for sid in sids:
            for f in ("scenario.yaml", "sealed.yaml", "rubric.yaml"):
                z.write(SCEN / sid / f, f"scenarios/{sid}/{f}")
    print(f"packed {zpath} ({zpath.stat().st_size // 1024} KB, {len(sids)} scenarios)")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
