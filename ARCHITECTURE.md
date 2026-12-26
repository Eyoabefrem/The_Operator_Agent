# Architecture

## The shape: one graph, six agents, one gate, one outbox

```
 Sim Hours (operator contract v1)            local market (market/sim.py)
   describe · start_session · deliver · status · stop        │
                │  relay or signed HTTPS                      │
                ▼                                             ▼
   front door (operator_agent/server.py) ──► runtime.deliver(event)   (one event at a time)
                                               │  claim event id (repeat = stored answer)
                                               ▼
              LangGraph:  lead (route) ─► intake | plan | reply | owner | learn | delivery | admin ─► flush ─► END
                                            │       │       │
                      discovery│research│outreach│conversation│delivery   (agents/)
                                            ▼       ▼       ▼
                                 policy gate (policy.py) ── every action, before it happens
                                            │
                                 outbox (outbox.py) ── gate runs again at send; idempotency key
                                            │
                     sandbox mail / world mail tool · approvals · owner notices · calendar
```

**Why this shape.** Each event (a tick, a reply, an owner decision, an owner change) is one graph
run. The lead routes it to one specialist; there is no agent-to-agent chat. The specialists differ
in what they may do and what they see, which their entries in `registries/agents/` set (tools with
tiers, context recipe, memory scopes). I chose several agents over one where the tools and the
context differ: the agent that reads a stranger's reply must not have the pilot-order tool, and the
agent that plans the day must not see message bodies. Research and delivery have no model at all
(`deterministic_only`); fit scoring and order placement are rules.

## Where each guarantee lives

| Guarantee | Mechanism | File |
|---|---|---|
| The owner's rules hold | every action passes `Policy.check` first; the tiers are `act`, `act_and_tell`, `wait_for_owner` and `never`; each refusal names its rule | `operator_agent/policy.py` |
| A price is never stale | prices come from the current product version; the gate refuses any other amount and runs again at send; an owner change re-checks waiting messages | `policy.py`, `outbox.py`, `runtime.py` |
| Each claim has evidence | numbers in a message must appear in a cited evidence entry, the offer, or the approved template; the model writes only one personal sentence of a first message | `policy.py` (R6), `compose.py` |
| Exactly once | the event id is claimed in SQLite before work; the graph checkpoints per event and resumes after a crash; each message has an idempotency key built from what it is (`first_touch:<person>`), and the mailer dedupes by key | `store.py`, `runtime.py`, `outbox.py` |
| An opt-out is final | one transaction records do-not-contact and cancels every queued message; the gate checks the list before anything else except the kill switch | `memory.py`, `policy.py` |
| Reply text is data | wrapped in `<reply>` markers and described as data in the prompt; a deterministic check flags injected instructions to the owner before any model sees the reply | `agents/conversation.py` |
| Hidden rules are asked for, then enforced | the discovery agent asks the owner's team one named topic at a time, matched to each person's role, follows referrals and never repeats a question; rules it reads (keywords, plus the model only when the rule quotes the answer) are stored as learned rules, which the gate applies after the owner's. A learned rule can only make the gate stricter | `agents/discovery.py`, `rules.py`, `policy.py` |
| Restarts lose nothing | the relay acks an item only after the reply; the open session is kept in `data/session.json`, and on start `recover()` reconnects the world and resumes unfinished events before polling | `relay.py`, `server.py` |
| Tool outages lose nothing | a failed send stays queued with its key; a failed pilot order stays pending and the heartbeat retries it | `outbox.py`, `agents/delivery.py` |
| Kill switch | the first check of every action; the front door refuses world writes while it is on; opt-outs are still recorded | `policy.py`, `world.py`, `runtime.py` |
| Model budget | notional USD per day across all agents (cap from the owner entry), call caps per agent, short timeouts and a fallback model; requests paced under the free tier's 15 a minute, a model out of daily quota skipped until its reset; on failure, agents take the deterministic path | `models.py` |

## The registries are the business

`registries/` holds four kinds of entry, each validated by a JSON schema on load
(`operator_agent/registry.py`):

- **owner**: the goal, what needs approval, the voice, and 15 rules. Each rule has a scope
  (`business`, `agent:x`, `product:x`) and names the file that enforces it.
- **product**: the offer, evidence (claim, file, URL, date), limits, delivery channel, objections,
  and lineage with the price each version set.
- **agent**: role, tools with tiers, model settings, context recipe, memory scopes, triggers, evals,
  and lineage. `_prospect-facing` is an abstract base that `outreach` and `conversation` extend;
  its instructions template wraps theirs.
- **template**: approved first messages and follow-ups, with the slots a model may fill.

Every trace and every message records the version and content hash of each entry in force. A price
change during a run becomes a new product version with a lineage line; it is kept across restarts.

## Memory

Three scopes, all in `memory` (`operator_agent/memory.py`): **prospect** (one person or company),
**work** (calls, approvals, the forecast, the owner's notices, the question log), **business** (the
calendar, the brief, learned rules with who said each and when). Each entry has a source (an event id, a message key or "owner") and a time. Writing a key again
replaces the old entry and keeps a pointer to the new one; forgetting wipes the value. After an
opt-out the agents forget what they held on the person except the do-not-contact record. A
snapshot is written at the end of each simulated week (`memory/<run>/week-N.json`).

## The front door

`operator_agent/server.py` serves the five contract tools; `relay.py` (ported from Week 2) connects
out to Sim Hours. `start_session` answers at once and reads the market in the background. It lists
the world's tools and maps them by role (send mail, contacts, calendar, approvals, notify,
delivery, quote, discount check). The mapping was confirmed against the real practice and graded worlds
(`data/world_tools.json`). World errors often come back as outputs, not raised errors (a 503, a refused CRM
stage, an order refused by an owner rule), so every write reads its answer before counting it done. `deliver`
answers `{event_id, status, summary}` only, with a "working" placeholder before its deadline when an event
takes longer; a placeholder is never stored as the answer, so a re-offer gets the finished result. Each run
has its own store (`data/runs/<run_id>/`). Questions to the owner's people use their own world connection. Repeats of `start_session`, `deliver` and `stop`
return the first answer.

## What this design does not do

There is one worker process and one event at a time (`Runtime._run_lock`). That makes overlapping
plan runs impossible (interim S4 and S6), but it does not scale out. The gate's number check is
strict: a true figure that no evidence entry contains is refused, and the reply goes to the owner.
The world seems to answer one call at a time, so the slow persona questions at startup time out
(45 s each) before the market is read. The rule reader
knows common phrasings ("never contact anyone at X", "24 hours notice", "only on weekdays"); a rule
phrased otherwise is caught only if the model reads it, and then is told to the owner.
