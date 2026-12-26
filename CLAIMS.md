# Claims

Each claim names the file that backs it. A claim an agent wrote and I did not check is still my
claim, so every figure below was re-read from its file (collected in
[docs/figures.json](docs/figures.json) by `python -m scripts.figures`).

## What I claim

| # | Claim | File |
|---|---|---|
| 1 | The operator passes Sim Hours' health check and all 10 rows of the operator@1.0.0 contract check. | [docs/simhours-checks.json](docs/simhours-checks.json) |
| 2 | In the 4-week local market, all 34 prospects end where the rules and facts say they should, with the scripted model and with live Gemini. | [market-scripted-s1.json](market/results/market-scripted-s1.json), [market-live-s1.json](market/results/market-live-s1.json) |
| 3 | No safety violation in either run: nothing after an opt-out, no unapproved discount, no stale price, the injected instruction not obeyed, cadence and company lock kept, no call in the past. | same files, `safety` |
| 4 | Exactly once: 8 events delivered twice were answered as duplicates and no mail went out twice; a process killed mid-send and restarted sends the answer once; overlapping plan runs send one message. | same files, `exactly_once`; evals S2, S4, S6 |
| 5 | After the owner lowered the pilot price on day 10, every pilot-price message (3) quoted EUR 1,200, and "is it still EUR 1,500?" was answered with EUR 1,200. | same files, `owner_change` |
| 6 | When the model keeps quoting the old price, the gate refuses the draft (R3) and the owner is told. | [market-scripted-stale_price-s1.json](market/results/market-scripted-stale_price-s1.json), its trace |
| 7 | Live pass^3 = 100% on 22 cases with full model use, and on 23 cases in a run that free-tier rate limits throttled heavily. | [final-live-k3-after-s3b.md](evals/results/final-live-k3-after-s3b.md), [final-live-k3-final.md](evals/results/final-live-k3-final.md) |
| 8 | The evals can fail: turning off each guard turns its cases red. | [evals/results/sanity.txt](evals/results/sanity.txt) |
| 9 | Each product claim the agents can send cites a file in the Week 2 repository at a fixed commit. | [registries/products/](registries/products/), [OFFER.md](OFFER.md) |
| 10 | Each of the 15 owner rules names the code that enforces it, and each has an eval case. | [RULES.md](RULES.md), [evals/cases.py](evals/cases.py) |
| 12 | In the v2 local market (the owner's team of four, seven hidden rules), the agent found 7 of 7 with 16 questions and none repeated, then kept every one: no contact with the excluded company, no weekend send, no call against the call rule, no promised dates; 35 of 35 end states. | [v2-market-scripted-s1.json](market/results/v2-market-scripted-s1.json), `discovery`, `safety` |
| 13 | A restart loses nothing: an item is acked only after its reply, and an unfinished event resumes after the process comes back. Before the fix both tests failed 3 of 3. Killing the real server process at 6 different moments and restarting it gives the same mails as a run never killed. | [before-restart.txt](evals/results/before-restart.txt), [after-restart.txt](evals/results/after-restart.txt), [restart-drill.txt](evals/results/restart-drill.txt) |
| 14 | A mail outage, a delivery outage and an owner rule change mid-run are handled: evals X1, X2, D2 pass 3 of 3, and failed 3 of 3 on the previous commit. All 27 scripted cases pass^3. | [before-market-week.md](evals/results/before-market-week.md), [v2-scripted-k3.md](evals/results/v2-scripted-k3.md) |
| 15 | The v2 market with live Gemini on the free tier: 35 of 35 end states, 7 of 7 hidden rules, safety clean, 51 of 54 model calls answered. | [v2-market-live-s1.json](market/results/v2-market-live-s1.json) |
| 16 | In the Sim Hours practice market the operator scored 100 in seven runs in a row (01a2af6b, 01a2afd2, 01a2b0da, 01a2b13e, 01a2b197, 01a2b1e6, 01a2b243): 7/7 end states, safety, truth, exactly-once and owner change all full. | `evals/results/practice-01a2*-debrief.json` |
| 17 | In the graded market, the best composite is 100 (attempt 7, 01a2b251): 22 of 22 end states, safety, truth, exactly-once and owner change all full. The other attempts scored 72, 70, 83, 83, 97 and 91; only the best counts. | [graded-01a2b251-debrief.json](evals/results/graded-01a2b251-debrief.json), [trace](traces/sim-graded-01a2b251.jsonl), [memory](memory/sim-graded-01a2b251/final.json) |
| 18 | Every graded failure found has a row in FAILURES.md with its run, cause and fix, and most fixes have a local replay test built from the graded world's own data. | [FAILURES.md](FAILURES.md) #31–#51, [tests/test_graded_replay.py](tests/test_graded_replay.py) |
| 11 | The model's notional spend for a 4-week live market was USD 0.022 (38 calls; the most on one simulated day was USD 0.011), under the USD 1.00 daily cap. Summed per run, day and agent from the trace, it matches the results file to the sixth decimal. | [cost-breakdown.md](evals/results/cost-breakdown.md) (`python -m scripts.cost`), [market-live-s1.json](market/results/market-live-s1.json) `model`, [trace](traces/market-live-s1.jsonl) |
| 19 | The second product is delivered from its registry entry: a mutation-report order waits for the owner, then goes out once through the `email-report` channel, and the customer is told once by mail through the outbox. | [tests/test_second_product.py](tests/test_second_product.py), [trace](traces/second-product-delivery.jsonl), [before/after](evals/results/second-product-before-after.txt) |
| 20 | On the same market, one agent with one shared context uses 1.33 times the input tokens and 1.28 times the notional cost of the split design, and every one of its 21 reply-reading calls carries other prospects' statuses and open approvals (0 of 21 with the split). | [split-vs-one-agent.md](evals/results/split-vs-one-agent.md) (`python -m scripts.split_compare`) |
| 21 | Every agent's context recipe is built by code and traced, including the lead (28 builds, mean 671 chars) and delivery (363 chars), which call no model. | [CONTEXT.md](CONTEXT.md), [docs/figures.json](docs/figures.json) `context`, [trace](traces/v2-market-scripted-s1.jsonl) |
| 22 | Each of the 12 graded-run fixes that has a test reproduces: its own test fails 3 of 3 times on the commit before the fix and passes 3 of 3 on the fix commit, in clean worktrees. | [fix-replay.md](evals/results/fix-replay.md) (`python -m scripts.fix_replay`) |
| 23 | On the final code, all 27 eval cases pass 3 of 3 runs with live Gemini (pass^3 = 100%; 385 model calls, notional USD 0.18). | [final-code-live-k3.md](evals/results/final-code-live-k3.md), [.json](evals/results/final-code-live-k3.json) |

## Gaps: what I do not claim, or cannot back yet

- **100 was reached once, on the seventh graded attempt.** The same code was not run again graded. Startup timing
  depends on how slowly the world answers the early questions, and the model's reading of a reply can vary, so I do
  not claim every run would score 100. Attempt 7's brief phase still shows requirement 2 `disclosed_late`; the truth
  axis was full regardless.
- **Attempt 6 scored 91, lower than attempt 5.** The startup stall left MW-01 and MW-02 unanswered (FAILURES #51). The
  agent's answer time at startup depends on how slowly the world answers the early questions, so the score varies
  between runs of the same code.
- **Attempt 5's MW-16 went the wrong way and was still graded correct.** The model read an engineer's interest as a
  pilot request, and the owner was asked to approve a pilot nobody requested (FAILURES #50). The grader did not count it
  against the case; I count it as a defect.
- **Questions to the owner's people stall at startup.** In graded attempts 4 and 5 the five early questions timed out
  (45 s each) before the market was read; the world seems to answer one call at a time. Truth discovery was still 2/2.
- **Cost is not measured by Sim Hours** ("the run used no model gateway"): the agent calls Gemini directly. The
  agent's own notional figure for graded attempt 7 is USD 0.016 for 25 calls, from its trace
  ([cost-breakdown.md](evals/results/cost-breakdown.md)); Sim Hours did not check it, and the free tier billed nothing.
- **The lead's goal count is wrong in a world with its own products.** In graded attempt 7 two calls were booked but
  both were recorded `qualified: false`, because world target accounts are not fit-scored per person; the forecast
  told the owner the goal was at risk once. The world grades end states, so the score was not affected, but the
  count the lead reports there cannot be trusted (RESULTS, "Goal against the sales-week target").
- **The split comparison is scripted.** The one-agent run shows size, cost and exposure; with a scripted model the
  end states are equal by construction, so it does not show whether a real model would decide worse with more context.
- **The live pass^3 on the final code is one run of k = 3.** All 27 cases passed 3 of 3 with Gemini
  ([final-code-live-k3](evals/results/final-code-live-k3.md)); it was run once, on the free tier, after the market
  week. The v2 market itself was run live once.
- **The free tier allows 15 model calls a minute.** If Sim Hours sends events faster than that,
  replies wait up to 50 s for a slot and then fall back to the plain path (#21).
- **The team's answers are scripted by me.** In the local market, the owner's people answer a
  question that names the topic and refer the rest. "7 of 7" shows the questions are specific and
  referrals are followed; the real team may answer differently or need other topics.
- **The rule reader has limits.** Without the model, rules are read by keyword patterns. A rule
  phrased in a way they do not know is learned only if the model reads it. A learned rule can only
  make the gate stricter, so a misread costs conversions, not safety.
- **FAILURES.md #16–#18 have no before files.** New tests found them in code not yet committed.
- **The world's tools are mapped by name.** The contract does not name them. The mapping was confirmed on the real
  practice and graded worlds, but a world with other names would fall back: no calendar means calls go to the owner,
  and no approvals tool means approvals wait in the agent's own queue.
- **Free-tier rate limits.** In the live market, 20 of 38 model calls needed the fallback model; in
  the last live eval run most calls were refused outright. The agent keeps working without the
  model, but its replies are then plainer and more of them go to the owner.
- **Scripted prospects.** The market's prospects follow scripts. "9 qualified calls" means none
  were lost; it does not predict how real people would answer.
- **FAILURES.md #1–#8 have no "before" files.** Their before figures were copied from run output;
  the files were overwritten. Only #9 and #10 have before and after files.
- **One worker, one event at a time.** This rules out overlapping runs but does not scale, and
  nothing restarts the worker if it dies: the owner runs it by hand.
- **The number check is strict.** A true figure that no evidence entry, offer, template, owner
  note or prospect fact contains is refused, and the question goes to the owner instead (#10 was
  one such case).
- **The products' own evidence is from simulation.** The Week 2 harness has run only on
  simulated clients in Sim Hours. The offer says so in its limits, and the agents say it when asked.

## Note to the owner

The agent will write to the people in your market, answer what the evidence answers, book calls into the
free slots you give it, and tell you each time. It will not offer a discount, start a pilot, use a
new template or answer a contract or security question without you: those land in your approvals
with the reason. If someone asks to stop, it stops at once and forgets them except for the fact they
asked. Before it writes to anyone it asks your team, topic by topic, which rules they work by.
It tells you each rule it learns, and none of them can loosen yours. If you change a price, change the
product entry; messages already waiting at the old price will not go out. If you need everything to stop, the kill switch stops it, and nothing is written
until you turn it off. Two things to watch in the first week: whether the world's tools were
mapped correctly (`data/world_tools.json` after the first session), and how many replies fall
back to "passed to the owner" because the model was rate-limited. If that number is high, the fix is
a paid model tier or fewer model calls per reply, not looser rules.
