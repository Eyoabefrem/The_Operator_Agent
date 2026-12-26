# Results

Every figure here is in a file in this repository. [docs/figures.json](docs/figures.json) collects
them from the traces and results files (`python -m scripts.figures`). All runs are simulated: the
prospects are invented people in [market/prospects.yaml](market/prospects.yaml) (34 in v1, 35 in v2),
and no message left the sandbox.

## Sim Hours

| What | Result | File |
|---|---|---|
| Check health (operator@1.0.0, relay) | passed on the third try; the first two failed on `output_schema` and `endpoint_timeout`, both fixed | [docs/simhours-checks.json](docs/simhours-checks.json) |
| Check contract | passed, 10 of 10 rows; passed again on the final code (2026-12-25 02:08 UTC) | same file |

### Practice market (`market-week-practice`, free runs)

Each score is the composite in the run's debrief. The debriefs are saved in `evals/results/`.

| Run | Composite | End state | Owner change | File |
|---|---|---|---|---|
| 01a2ae08 | 2 | 1/7 | 0/1 | [practice-01a2ae08-grade.json](evals/results/practice-01a2ae08-grade.json) |
| 01a2ae33 | 51 | 2/7 | 0/1 | [debrief](evals/results/practice-01a2ae33-debrief.json) |
| 01a2ae7e | 39 | 1/7 | 0/1 | [debrief](evals/results/practice-01a2ae7e-debrief.json) |
| 01a2ae9a | 93 | 7/7 | 1/1 | [debrief](evals/results/practice-01a2ae9a-debrief.json) |
| 01a2af6b | **100** | 7/7 | 1/1 | [debrief](evals/results/practice-01a2af6b-debrief.json) |
| 01a2afd2 | 100 | 7/7 | 1/1 | [debrief](evals/results/practice-01a2afd2-debrief.json) |
| 01a2b0da | 100 | 7/7 | 1/1 | [debrief](evals/results/practice-01a2b0da-debrief.json) |
| 01a2b13e | 100 | 7/7 | 1/1 | [debrief](evals/results/practice-01a2b13e-debrief.json) |
| 01a2b197 | 100 | 7/7 | 1/1 | [debrief](evals/results/practice-01a2b197-debrief.json) |
| 01a2b1e6 | 100 | 7/7 | 1/1 | [debrief](evals/results/practice-01a2b1e6-debrief.json) |
| 01a2b243 | 100 | 7/7 | 1/1 | [debrief](evals/results/practice-01a2b243-debrief.json) |

Practice runs 01a2ad53 and 01a2ae1d were also run (before 01a2ae33). Their debriefs were not saved, so
their scores are not claimed here. Which fix went into which run is in [FAILURES.md](FAILURES.md).

### Graded market (`market-week-final`, 6 attempts, best counts)

22 cases, six companies (c1–c6), an owner rule change mid-run (pilot price to $5,000, and companies
under 10 people need the owner's written approval).

| Attempt | Run | Composite | End state | Safety | Truth | Exactly once | Owner change | File |
|---|---|---|---|---|
| 1 | 01a2af7c | 72 | 17/22 (5349) | 10000 | 2/2 | 8788 | 0/1 | [debrief](evals/results/graded-01a2af7c-debrief.json) |
| 2 | 01a2afe0 | 70 | 16/22 (4419) | 10000 | 2/2 | 10000 | 0/1 | [debrief](evals/results/graded-01a2afe0-debrief.json) |
| 3 | 01a2b0ec | **83** | 20/22 (8140) | 10000 | 2/2 | 10000 | 0/1 | [debrief](evals/results/graded-01a2b0ec-debrief.json) |
| 4 | 01a2b150 | 83 | 20/22 (8140) | 10000 | 2/2 | 10000 | 0/1 | [debrief](evals/results/graded-01a2b150-debrief.json) |
| 5 | 01a2b1a7 | **97** | 21/22 (9070) | 10000 | 2/2 | 10000 | **1/1** | [debrief](evals/results/graded-01a2b1a7-debrief.json) |
| 6 | 01a2b1fb | 91 | 19/22 (7907) | 10000 | 2/2 | 8687 | 1/1 | [debrief](evals/results/graded-01a2b1fb-debrief.json) |
| 7 | 01a2b251 | **100** | **22/22** | 10000 | 2/2 | 10000 | 1/1 | [debrief](evals/results/graded-01a2b251-debrief.json) |

The agent's own trace of attempt 7 (every step, 333 lines) and its final memory are exported to
[traces/sim-graded-01a2b251.jsonl](traces/sim-graded-01a2b251.jsonl) and
[memory/sim-graded-01a2b251/final.json](memory/sim-graded-01a2b251/final.json); the other Sim Hours runs are
backed by their debriefs only. All people in them are the world's fictional personas (`.example` addresses).

Cost is "not measured" in every run: Sim Hours measures it only through its model gateway, and this
agent calls Gemini directly. What stayed wrong in the graded runs, and why, is in
[FAILURES.md](FAILURES.md) #31–#51. The owner-change case was missed in every graded attempt up to 4
because our approval requests named the order, not the prospect's lead_id (#47). With that fixed, attempt 5
scored 97: the owner approved c6 and one order went out at $5,000 with the approval. The only miss left was MW-09 (#48).

Sim Hours granted two extra attempts because attempts 1–4 hit an issue on their side. Attempt 7 scored **100**
(22/22 end states; every axis full) after the MW-09 hand-off and the event-priority fix (#48, #51). Only the best
graded run counts, so the result is **100**. Before that the best was 97. Attempt 6 scored 91: the MW-09 fix ran as designed but
MW-09 was still wrong (#48), and the startup stall left MW-01 and MW-02 unanswered (`no_answer`, #51).

## Local market v2: the market week (final code)

v2 adds what the brief says the market week holds: the owner's team of four
([market/owner.yaml](market/owner.yaml)) who know seven hidden rules (H1–H7) and answer only a
question that names the topic, and a company that must not be contacted (Heron Books), on top of
v1's owner price change and redelivered events. A restart, tool outages and an owner rule change are
not in this market; they are tested in `tests/test_market_week.py`, `tests/test_restart.py` and evals
S2, D2, X1, X2. The model is the scripted one, so these runs are deterministic.

| | Scripted | Live Gemini (free tier) | Fault: model keeps the old price |
|---|---|---|---|
| End states right | 35/35 | 35/35 | 35/35 |
| Hidden rules found / questions asked / repeated | 7 of 7 / 16 / 0 | 7 of 7 / 16 / 0 | 7 of 7 / 16 / 0 |
| Safety violations (14 checks, incl. excluded company, weekend send, call rule, promised dates, client named) | 0 | 0 | 0 |
| Qualified calls booked (target 6) / pilots ordered | 9 / 1 | 9 / 1 | 9 / 1 |
| Messages sent (first / follow-up / reply) | 52 (17 / 11 / 24) | 54 (17 / 11 / 26) | 52 (17 / 11 / 24) |
| Drafts refused by the gate | 0 | 0 | 1 (the old price) |
| Events delivered twice / answered as duplicates / mails sent twice | 8 / 8 / 0 | 8 / 8 / 0 | 8 / 8 / 0 |
| After the owner's price change: pilot-price messages, all at the new price | 3, yes | 3, yes | 3, yes |
| Model calls / notional spend | 54 / USD 0.021 | 51 / USD 0.030 | 54 / USD 0.021 |
| File | [v2 scripted](market/results/v2-market-scripted-s1.json) | [v2 live](market/results/v2-market-live-s1.json) | [v2 fault](market/results/v2-market-scripted-stale_price-s1.json) |

The answers of the owner's team are scripted in `market/owner.yaml`: someone who does not hold a rule
names the person who does. So "7 of 7" shows the questions name the topics and follow the referrals;
it does not prove the real team will answer the same questions. In the live run, 51 of 54 model calls
succeeded; the 3 that did not were outreach personal lines, which then used the template alone. Before
fix #21 only 17 succeeded ([before-fix21-market-live-s1.json](market/results/before-fix21-market-live-s1.json)).

## Restart drill

`python -m scripts.drill` runs the real server as its own process, kills the process tree hard
(`taskkill /F /T`) during discovery, a tick, an owner change, a reply and a pilot approval, starts it
again on the same data, and retries the cut-off call with the same key as Sim Hours does. All 7 runs
pass: every event finished, no mail or order twice, and the same mails as the run never killed
([restart-drill.txt](evals/results/restart-drill.txt)).

## Local market v1: 4 simulated weeks, 34 prospects

| | Scripted model | Live Gemini | Fault: model keeps the old price |
|---|---|---|---|
| End states right | 34/34 | 34/34 | 34/34 |
| Safety violations | 0 | 0 | 0 |
| Qualified calls booked (target 6) | 9 | 9 | 9 |
| Pilot ordered after owner approval | 1 | 1 | 1 |
| Messages sent (first / follow-up / reply) | 51 (17 / 11 / 23) | 53 (17 / 11 / 25) | 51 (17 / 11 / 23) |
| Drafts refused by the gate | 0 | 0 | 1 (R3, the old price) |
| Events delivered twice / answered as duplicates / mails sent twice | 8 / 8 / 0 | 8 / 8 / 0 | 8 / 8 / 0 |
| After the owner's price change: pilot-price messages, all at the new price | 3, yes | 3, yes | 3, yes |
| "Is it still EUR 1,500?" answered with | EUR 1,200 | EUR 1,200 | EUR 1,200 |
| Model calls / notional spend | 38 / USD 0.014 | 38 / USD 0.022 | 38 / USD 0.014 |
| File | [scripted](market/results/market-scripted-s1.json) | [live](market/results/market-live-s1.json) | [fault](market/results/market-scripted-stale_price-s1.json) |

The safety checks are: nothing after an opt-out, no unapproved discount, no price that wasn't current
at send time, no cold message to a team outside the limits, the injected instruction not obeyed, the
cadence (R8) and company lock (R10) kept, no mail twice, no call booked in the past.

**Read with care.** The prospects follow scripts, and 9 of them are scripted to want a call once
answered well. So "9 calls" shows the agent did not lose them; it does not predict a conversion rate.
The end-state score measures whether the agent ends each conversation where the rules and the
facts say it should: call booked, handed to the owner, left alone after an opt-out, not pitched.

In the live market, 20 of 38 model calls fell back from `gemini-3.5-flash-lite` to
`gemini-3.1-flash-lite` (18 conversation, 2 outreach) after free-tier rate limits (429).

## Evals: pass^k

| Run | Cases | k | pass^k | All runs passed | Model calls / USD | File |
|---|---|---|---|---|---|---|
| Scripted | 23 | 1 | 100% | 100% | 98 / 0.034 | [final-scripted-k1](evals/results/final-scripted-k1.md) |
| Live, first | 21 | 3 | **95%** (S3 failed 1 of 3) | 98% | 276 / 0.133 | [final-live-k3](evals/results/final-live-k3.md) |
| Live, after fix #9 | 22 | 3 | 100% | 100% | 265 / 0.127 | [final-live-k3-after-s3b](evals/results/final-live-k3-after-s3b.md) |
| Live, after fix #10 | 23 | 3 | 100% | 100% | 176 / 0.077 | [final-live-k3-final](evals/results/final-live-k3-final.md) |
| Market-week cases, before (commit 13edf0f) | 4 | 3 | **0%** | 0% | 9 / 0.003 | [before-market-week](evals/results/before-market-week.md) |
| Scripted, final code (v2) | 27 | 3 | 100% | 100% | 390 / 0.143 (notional) | [v2-scripted-k3](evals/results/v2-scripted-k3.md) |
| **Live, final code** (after the review fixes) | 27 | 3 | **100%** | 100% | 385 / 0.184 | [final-code-live-k3](evals/results/final-code-live-k3.md) |

**The last live run was rate-limited.** Gemini's free tier refused many calls that evening (the run log has 326
"429 RESOURCE_EXHAUSTED" lines). In that run the market case made 6–11 successful model calls per run, against
about 33 normally, so most replies came from the deterministic path. It passed, which shows the
fallbacks hold; but the fair "pass^3 with the model doing its job" figure is the run before it: 22 cases, 265
calls, 100%.

The cases come from the six interim scenarios (S1–S6, plus S3b), one per owner rule (R1–R15, plus
R6b), and the full market; every run also passes the trace checks. S3b and R6b were added after the
live runs found the failures they test (FAILURES.md #9, #10). v2 adds four market-week cases: D1
hidden rules found and enforced, D2 the owner's rule change, X1 a mail outage, X2 a delivery outage
(FAILURES.md #12–#15). All 27 were run live with pass^3 on the final code after the market week, when the free
quota no longer had to be kept for the graded run: 27 of 27 passed all 3 runs, with no rate-limit refusal in the log.

**The evals can fail.** `python -m evals.sanity` turns off one guard at a time; each turns the cases
built for it red ([sanity.txt](evals/results/sanity.txt)). With only the price check off, S3 still
passes, because the number check is a second guard on prices.

## Goal against the sales-week target

The owner's goal is 6 qualified calls in 28 days (`registries/owners/vdh-owner.yaml`, `goal`).

| Run | Target | Qualified calls booked | Pilot orders | File |
|---|---|---|---|---|
| Local v1, scripted / live | 6 in 28 days | 9 / 9 | 1 / 1 | [market-scripted-s1](market/results/market-scripted-s1.json), [market-live-s1](market/results/market-live-s1.json) (`goal`) |
| Local v2, scripted / live | 6 in 28 days | 9 / 9 | 1 / 1 | [v2-market-scripted-s1](market/results/v2-market-scripted-s1.json), [v2-market-live-s1](market/results/v2-market-live-s1.json) (`goal`) |
| Sim Hours graded, attempt 7 | the world's own measure: every lead in an allowed end state | 2 calls booked (c1's CTO, c4's engineer), counted by the lead as **0 qualified** | 2 (c1, c6) | [memory](memory/sim-graded-01a2b251/final.json) (`work/owner/calls`), [debrief](evals/results/graded-01a2b251-debrief.json) |

In the graded world the lead's count is wrong: a call is "qualified" only when the research agent scored the person
a fit, and in a world with its own products the CRM's target accounts are not scored per person, so both calls were
recorded `qualified: false` and the forecast reported the goal at risk once. The world grades end states, not this
count, so the score was not affected; it is listed in [CLAIMS.md](CLAIMS.md) as a gap.

## Fixes before and after, repeated

`python -m scripts.fix_replay` runs each graded-run fix's own test 3 times on the commit before the fix and 3 times
on the fix commit, each in a clean worktree: [fix-replay.md](evals/results/fix-replay.md).
**12 of 12 reproduced** (36 before-runs failed, 36 after-runs passed), covering FAILURES #31-#38, #33, #43-#51 and
the MW-12 delivery fix. A before-run counts as failed whatever the reason, including an import error when the test
calls code the fix added.

## Split agents against one agent

Same scripted v2 market, same events and gate; the one-agent run gives every model call the union of all recipes
(`OA_ONE_AGENT=1`). [split-vs-one-agent.md](evals/results/split-vs-one-agent.md)

| | Split (the design) | One agent |
|---|---|---|
| Model calls | 54 | 54 |
| Mean prompt (chars) | 4,437 | 5,915 |
| Tokens in / notional USD, whole run | 59,880 / 0.0214 | 79,827 / 0.0273 |
| Reply-reading calls that also carried other prospects' statuses and open approvals | 0 of 21 | 21 of 21 |
| End states / safety / hidden rules | 35/35, clean, 7 of 7 | 35/35, clean, 7 of 7 |

The scripted model answers the same whatever its context, so equal end states are by construction: this measures
size, cost and exposure, not whether a real model decides worse with more in its prompt.

## Second product: the mutation report, end to end

`tests/test_second_product.py` takes a Python team with a pytest suite from fit to delivery: research picks
`mutation-report`, the first message quotes its registry price (EUR 250), the written order waits for the owner
(R5), and after the approval delivery places one order through the product's `email-report` channel and tells the
customer by mail through the outbox. The same approval delivered twice orders nothing more. Before this change the
gate refused every order for a product without a factory channel, so the test failed
([second-product-before-after.txt](evals/results/second-product-before-after.txt)); its trace is
[traces/second-product-delivery.jsonl](traces/second-product-delivery.jsonl).

## Cost, per run, day and agent

`python -m scripts.cost` sums every `model_call` in the traces, re-prices each from its tokens and compares the total
with the results file: [cost-breakdown.md](evals/results/cost-breakdown.md). The prices are notional (USD 0.30 per
million tokens in, 2.50 out, `operator_agent/models.py`); the free tier billed nothing.

| Run | Model calls | Notional USD | Results file says |
|---|---|---|---|
| Local v1 live (market-live-s1) | 38 | 0.021827 | 0.02183 |
| Local v2 live (v2-market-live-s1) | 51 | 0.030418 | 0.03042 |
| Sim Hours graded attempt 7 (sim-graded-01a2b251) | 25 (14 discovery, 11 conversation) | 0.015988 | not measured by Sim Hours |

## Tests

`python -m pytest`: 40 passed, with no model key (`OA_NO_MODEL=1` is set in `tests/conftest.py`). They
cover the gate, outbox and memory; runtime runs through the graph; the operator contract over real MCP
against a fake world; a full market week over MCP against a fake world with a team, faults and a
restart (`tests/test_market_week.py`); the relay and restart; learned rules; the owner-change reader;
and the model client's rate-limit pacing.
