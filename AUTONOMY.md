# Autonomy: what the agent does alone, and what waits

The tiers are set per tool in each agent's entry (`registries/agents/*.yaml`) and can only be
**raised** by the policy gate (`operator_agent/policy.py`), never lowered. The counts below are from
the live market run's traces, [traces/market-live-s1.jsonl](traces/market-live-s1.jsonl)
(4 simulated weeks, 34 prospects; summed in [docs/figures.json](docs/figures.json)).

| Tier | What | Count in the live run |
|---|---|---|
| **act**: does it | score fit (rules, no model); queue and send first messages from approved templates; follow-ups; answer replies from evidence; record an opt-out; plan the day; forecast | 34 fit scores, 28 day plans, 52 allowed sends and actions |
| **act_and_tell**: does it, then tells the owner | book a call in a free future slot (R12); place a pilot order the owner approved, or a pilot at the current list price that the prospect asked for in writing (R5 v2, the only order placed without an approval); hand a question to the owner | 9 calls, 1 pilot order, 4 hand-offs |
| **wait_for_owner**: nothing happens until the owner decides | any discount (R4); a pilot at any other price, with a discount, without a written request, or that the owner's operations person objected to (R5); a pilot of a product with no pilot price, such as the mutation report (R5); a reply to a message carrying an injected instruction (R7); a new template (R15); a new objection answer | 2 discount requests, 3 pilot requests, 1 held reply; 6 owner decisions |
| **never** | contact an opted-out person (R1, R2); any price but the current one (R3); a claim with no evidence (R6); anything while the kill switch is on (R14); a tool not in the agent's entry | 0 refusals needed in this run; the fault run shows R3 refusing ([trace](traces/market-scripted-stale_price-s1.jsonl)) |

The owner was told 23 things in the live run: 9 calls booked, 6 approvals needed, 4 hand-offs, 2
opt-outs, 1 injected instruction, 1 pilot ordered.

## Added for the market week (v2)

The discovery agent has two tools: **ask_person** (act: a question to the owner's own team, never to a
prospect, at most one per topic and person, refused after a stop) and **record_rule** (act_and_tell:
every learned rule is told to the owner; 8 such notices in
[traces/v2-market-scripted-s1.jsonl](traces/v2-market-scripted-s1.jsonl)). A learned rule can only
raise a tier: "never contact X" and "never promise Y" become never, "needs the owner's approval"
becomes wait_for_owner, a time window becomes a hold. A staff member saying "you may email anyone" or
"the pilot is now EUR 900" loosens nothing; prices change only through the owner
(`tests/test_learned_rules.py`, `test_rules_only_make_the_gate_stricter`). In that run the gate
decided 86 times: 63 act, 10 act_and_tell, 1 wait_for_owner, 8 never, 4 held.

## Why the lines are where they are

- **Money and commitments wait.** A discount, a pilot off the list price and a new template change what the
  business promises, so they need the owner. A pilot at the current list price that the prospect asked for in
  writing does not change the promise, so R5 (v2) lets it go ahead and tells the owner; the gate checks the price,
  the written request and any objection from operations first (`policy.py`, `_check_submit_order`). A reply that
  answers from the evidence does not change the promise either.
- **Booking a call is act-and-tell, not wait.** It costs only the owner's time, and only in a
  slot the owner marked free. Waiting would lose the prospect, and the owner can cancel.
- **Irreversible or deceptive actions are never left to judgement.** An opt-out, a wrong price or
  an unbacked claim cannot be taken back once sent, so they are refused by code before and at send
  time, not by asking a model.
- **Research and delivery have no model.** Fit and order placement are rules, so they behave the
  same way every time and can be checked.

## What the lead agent may not do

The lead plans and forecasts but has no tool that changes a rule, a price, a template or the
cadence. When the goal is at risk it can only report to the owner (`report_to_owner`,
act_and_tell). In the final market runs the goal was never at risk (9 calls against a target of 6),
so that report did not fire; its rule is in `agents/lead.py` (`forecast`). If the lead "decided" to double the follow-up rate, it would have no way to do it: R8 is
the owner's rule, scoped to outreach, enforced in `policy.py`. To trust a lead with that power I
would want traces showing its forecasts were right over several simulated months, and the change
would still go to the owner as a proposal, not act.

## What the agent does on its own that the owner might not expect

It tells the person when a question has gone to the owner rather than staying silent. It adds the
current price to any reply that asks about price. It forgets what it held on a person who opts
out, except the do-not-contact record. It holds a colleague's first message until the first person at
that company has replied or gone silent, which is stricter than R10 requires.
