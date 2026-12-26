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
run. The lead routes it to one specialist; agents do not chat with each other. Each specialist's
tools, context recipe and memory scopes are set in `registries/agents/`. I used several agents
where the tools and the context differ: the agent that reads a stranger's reply must not have the
pilot-order tool, and the agent that plans the day must not see message bodies. Research and
delivery use no model (`deterministic_only`); fit scoring and order placement are rules. Against one agent with one shared context on the same
market, the split sends a quarter fewer input tokens, and none of its 21 reply-reading calls carries other
prospects' data, against all 21 ([split-vs-one-agent.md](evals/results/split-vs-one-agent.md)).

## Where each guarantee lives

| Guarantee | Mechanism | File |
|---|---|---|
| The owner's rules hold | every action passes `Policy.check` first; tiers `act`, `act_and_tell`, `wait_for_owner`, `never`; each refusal names its rule | `operator_agent/policy.py` |
| A price is never stale | prices come from the current product version; the gate refuses any other amount, again at send; an owner change re-checks waiting messages | `policy.py`, `outbox.py`, `runtime.py` |
| Each claim has evidence | numbers in a message must appear in a cited evidence entry, the offer or the approved template; the model writes one personal sentence of a first message | `policy.py` (R6), `compose.py` |
| Exactly once | the event id is claimed in SQLite before work; the graph checkpoints per event and resumes after a crash; each message has an idempotency key (`first_touch:<person>`) that the mailer dedupes on | `store.py`, `runtime.py`, `outbox.py` |
| An opt-out is final | one transaction records do-not-contact and cancels every queued message; the gate checks the list before anything but the kill switch | `memory.py`, `policy.py` |
| Reply text is data | wrapped in `<reply>` markers; a deterministic check flags injected instructions to the owner before any model sees the reply | `agents/conversation.py` |
| Hidden rules are asked for, then enforced | discovery asks the owner's team one named topic at a time, matched to each person's role, follows referrals, never repeats; learned rules can only make the gate stricter | `agents/discovery.py`, `rules.py`, `policy.py` |
| Restarts lose nothing | the relay acks an item only after the reply; on start `recover()` reconnects the world and resumes unfinished events | `relay.py`, `server.py` |
| Tool outages lose nothing | a failed send stays queued with its key; a failed pilot order stays pending and the heartbeat retries it | `outbox.py`, `agents/delivery.py` |
| Kill switch | the first check of every action; world writes refused while on; opt-outs still recorded | `policy.py`, `world.py`, `runtime.py` |
| Model budget | notional USD per day, call caps per agent, short timeouts, a fallback model, pacing under the free tier's 15 a minute; on failure, the deterministic path | `models.py` |

## The registries are the business

`registries/` holds four kinds of entry, each validated by a JSON schema on load
(`operator_agent/registry.py`): **owner** (goal, approvals, voice and 15 rules, each with a scope and
the file that enforces it), **product** (offer, evidence, limits, delivery channel, objections, and
price lineage), **agent** (role, tools with tiers, model settings, context recipe, memory scopes,
evals; `outreach` and `conversation` extend the abstract `_prospect-facing`), and **template**
(approved messages with the slots a model may fill). Each product names its delivery channel: the harness
goes to the factory, the mutation report through `email-report` (`tests/test_second_product.py`). Every trace and message records the version and
hash of each entry in force. A price change during a run becomes a new product version.

## Memory

Three scopes in `operator_agent/memory.py`: **prospect** (one person or company), **work** (calls,
approvals, the forecast, owner notices, the question log) and **business** (calendar, brief, learned
rules with who said each and when). Each entry has a source and a time; a rewrite keeps a pointer to
the new entry, and forgetting wipes the value. After an opt-out only the do-not-contact record stays.
A snapshot is written each simulated week (`memory/<run>/week-N.json`).

## The front door

`operator_agent/server.py` serves the five contract tools; `relay.py` (from Week 2) connects out to
Sim Hours. `start_session` answers at once and reads the market in the background, mapping the
world's tools by role (mail, contacts, calendar, approvals, notify, delivery, quote, discount check);
the mapping was confirmed on the real practice and graded worlds. World errors often come back as
outputs (a 503, a refused CRM stage, `owner_decision_required`), so every write reads its answer
before counting it done. `deliver` answers `{event_id, status, summary}` only, with a "working"
placeholder near its deadline that is never stored as the answer. Each run has its own store
(`data/runs/<run_id>/`), and repeats of `start_session`, `deliver` and `stop` return the first answer.

## What this design does not do

There is one worker and one event at a time (`Runtime._run_lock`), which rules out overlapping plan
runs but does not scale out. World events go ahead of queued discovery answers, but the world seems
to answer one call at a time, so slow persona questions at startup can still time out. The gate's
number check is strict: a true figure that no evidence entry contains is refused and sent to the
owner. The rule reader knows common phrasings; a rule phrased otherwise is caught only if the model
reads it, and is then told to the owner.
