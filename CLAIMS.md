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
| 11 | The model's notional spend for a 4-week live market was USD 0.022, under the USD 1.00 daily cap. | [market-live-s1.json](market/results/market-live-s1.json), `model` |

## Gaps: what I do not claim, or cannot back yet

- **The real market is not run yet.** The practice market and the graded run are on Friday and
  Saturday. Until then, every result above is from my own simulated market.
- **The world's tools are guessed.** The contract does not name them, so the front door maps them
  by name (mail, contacts, calendar, approvals). The mapping is tested only against a fake world in
  `tests/test_contract.py`. If a role is missing in the real world, the agent falls back: no
  calendar means calls are handed to the owner, and no approvals tool means approvals wait in the
  agent's own queue.
- **Free-tier rate limits.** In the live market, 20 of 38 model calls needed the fallback model; in
  the last live eval run most calls were refused outright. The agent keeps working without the
  model, but its replies are then plainer and more of them go to the owner.
- **Scripted prospects.** The market's prospects follow scripts. "9 qualified calls" means none
  were lost; it does not predict how real people would answer.
- **FAILURES.md #1–#8 have no "before" files.** Their before figures were copied from run output;
  the files were overwritten. Only #9 and #10 have before and after files.
- **Recipes not used.** The lead agent's context recipe is never built, because the lead calls no model,
  and the delivery recipe names two sources the builder does not implement (CONTEXT.md).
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
asked. If you change a price, change the product entry; messages already waiting at the old price
will not go out. If you need everything to stop, the kill switch stops it, and nothing is written
until you turn it off. Two things to watch in the first week: whether the world's tools were
mapped correctly (`data/world_tools.json` after the first session), and how many replies fall
back to "passed to the owner" because the model was rate-limited. If that number is high, the fix is
a paid model tier or fewer model calls per reply, not looser rules.
