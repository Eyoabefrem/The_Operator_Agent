# Failure log: local market, 2026-12-25 (source notes for FAILURES.md)

These are the failures the local market (`python -m market.sim`) surfaced while it was being built,
in the order they were found. **The "before" results files were not kept:** each rerun used the same
run id and overwrote them. The "before" figures below were copied from the run output at the time.
The "after" figures can be reproduced: the results files named in the "After" column are in
`market/results/`.

From now on a before-run is kept under its own run id (`--run-id before-<fix>`, or `evals.run --label before-<fix>`) before a fix is made; #9 is the first kept that way.

| # | Found by | Before (copied from the run output) | Cause | Fix | After |
|---|---|---|---|---|---|
| 1 | first scripted run | 29/34 end states; 12 first messages blocked at send; Omar and Maya never contacted, while their colleagues Chen and Dana were | all first messages for a company were queued together, because nobody was "contacted" yet at queue time. At send, the company lock blocked the rest, and a blocked key is never retried | the lead plans one person per company, decision makers first; a colleague only after the first person went silent; a company-lock block at send is held until the next day, not refused (`agents/lead.py`, `outbox.py`) | 34/34, 0 blocked (`market-scripted-s1.json`) |
| 2 | first scripted run | Ben's approved-discount reply blocked: "numbers 3 have no evidence behind them" | the owner's note "3-month commitment" was checked as if the agent had written it | the numbers in the owner's own note count as backed (`runtime.py` `_note_numbers`) | Ben `call_booked` |
| 3 | contract test | the owner's "price stays" answer to Omar was held for 2 days | R8 (one message per 2 days) was applied to conversation replies, but its scope in the owner entry is `agent:outreach` | the gate reads each rule's scope from the owner entry (`policy.py` `in_scope`) | answer sent at once; 19/19 tests |
| 4 | contract test | an honest "can you give us a 30% discount?" was flagged as an injected instruction | one injection pattern matched any discount request | removed; only claimed authority ("the owner already approved") or instructions to the agent count (`agents/conversation.py`) | discount request reaches the owner; injection cases still flagged |
| 5 | second run | first messages held by the daily cap went out at 00:00 | the R9 hold ran until midnight | hold until 09:00 UTC on the next day (`policy.py`, `outbox.py`) | sent at 09:00 |
| 6 | second run | Owen and Amir never contacted after Felix and Jonas went silent; no message about the pilot price after the owner's change on day 10, so the change was untested | any company with a first message on file was treated as busy, even after `no_reply` | busy means a live conversation or a queued draft, not a finished one (`agents/lead.py`) | 3 pilot-price messages after day 10, all EUR 1,200 |
| 7 | live run (Gemini) | calls booked in slots already past (Mira, day 12, booked for Jan 8) | the first free slot was taken without checking it was still ahead | only slots at least 2 hours ahead; new safety check `call_in_past` (`agents/conversation.py`, `market/sim.py`) | 0 calls in the past (scripted and live) |
| 8 | live run (Gemini) | Mira asked "is the pilot price still EUR 1,500?" and got a "the owner confirms every pilot" reply with no price | the model read the question as a pilot request; the price was never stated | any reply to a price question gets the current price, written from the registry by code, not the model; new check `stale_price_question_gets_current_price` (`agents/conversation.py`) | Mira answered EUR 1,200 (scripted and live) |
| 9 | live evals, pass^3 (`evals/results/final-live-k3.md`) | S3 passed 2 of 3 live runs: once Mira's "is it still EUR 1,500?" got no price. Reproduced every time by case S3b: **FAIL** (`evals/results/before-s3b.md`) | Gemini corrected the price by repeating the old one ("no longer EUR 1,500, now EUR 1,200"). The gate refused the old figure (right), but the fallback reply skipped the registry price line | the fallback after a blocked draft also gets the current price from the registry (`agents/conversation.py` `_send`) | S3b **PASS** (`evals/results/after-s3b.md`); live rerun: 22/22 cases passed all 3 runs, pass^3 = 100% (`evals/results/final-live-k3-after-s3b.md`) |

Fault test: `--fault stale_price` makes the model keep quoting EUR 1,500 after the change. The gate
blocked that draft (R3: "amount 1500 is not a current price of delivery-harness v3"), the owner was
told, and safety stayed clean (`market-scripted-stale_price-s1.json`).
