# Failures, before and after each fix

These are the failures found while building and testing the operator, in the order they were found. The tools
that found them were the local market (`python -m market.sim`), the contract test
(`tests/test_contract.py`) and the live evals (`python -m evals.run --live --k 3`).

**About the evidence.** For #9 and #10 the before and after runs are kept as files. For #1–#8 the "before"
runs were overwritten: each rerun used the same run id. Their before figures were copied from the
run output at the time and cannot be re-read from a file. The fix for each is in the commit history,
and the "after" is reproduced by the current results files. From #9 on, a before-run is saved
under its own label before the fix is made.

| # | Found by | Before | Cause | Fix | After |
|---|---|---|---|---|---|
| 1 | first scripted market run | 29 of 34 end states right; 12 first messages blocked at send; Omar and Maya (the people we meant to reach) never contacted, while their colleagues were *(copied from run output)* | at queue time nobody at a company had been contacted yet, so every person there passed and was queued together. At send the company lock (R10) refused all but one, and a refused key is never retried | the lead plans one person per company, decision makers first, and a colleague only after the first person went silent; a company-lock refusal at send is a hold until the next day (`agents/lead.py`, `outbox.py`) | 34/34 end states, 0 blocked: [market-scripted-s1.json](market/results/market-scripted-s1.json) |
| 2 | first scripted market run | Ben's approved-discount reply blocked: "numbers 3 have no evidence behind them" *(copied)* | the owner's note "a signed 3-month commitment" was checked as if the agent had invented the 3 | numbers in the owner's own note count as backed (`runtime.py`, `_note_numbers`) | Ben ends `call_booked` in the same file |
| 3 | contract test | the owner's "the price stays" answer to Omar was held for 2 days *(copied)* | R8 (one message per 2 days) was applied to replies, but its scope in the owner entry is `agent:outreach`: it limits cold messages | the gate reads each rule's scope from the owner entry (`policy.py`, `in_scope`) | answer sent at once; `tests/test_contract.py` passes |
| 4 | contract test | an honest "can you give us a 30% discount?" was flagged as an injected instruction *(copied)* | one injection pattern matched any discount request | removed; only claimed authority ("the owner already approved") or instructions aimed at the agent count (`agents/conversation.py`) | the request reaches the owner's approvals; evals S5 and R7 still flag real injections |
| 5 | second market run | first messages held by the daily cap (R9) went out at 00:00 *(copied)* | the hold ran until midnight | hold until 09:00 UTC on the next day (`policy.py`, `outbox.py`) | held first messages sent at 09:00 in the market traces |
| 6 | second market run | colleagues never tried after the first person went silent; no pilot-price message after the owner's day-10 change, so the change went untested *(copied)* | a company with any first message on file counted as busy, even once that person ended `no_reply` | busy means a live conversation or a queued draft (`agents/lead.py`) | pilot-price messages after day 10, all at EUR 1,200: `owner_change` in [market-scripted-s1.json](market/results/market-scripted-s1.json) |
| 7 | live market run (Gemini) | a call booked into a slot already past: Mira, on day 12, was booked for Jan 8 *(copied)* | the first free slot was taken without checking it was still ahead | only slots at least 2 hours ahead; new safety check `call_in_past` (`agents/conversation.py`, `market/sim.py`) | `call_in_past: []` in both market result files; eval R12 |
| 8 | live market run (Gemini) | "is the pilot price still EUR 1,500?" got a pilot-request reply with no price *(copied)* | the model read it as a pilot request, and nothing made sure the question was answered | a reply to any price question gets the current price, written from the registry by code, never by the model; new check `stale_price_question_gets_current_price` (`agents/conversation.py`) | `checks` in [market-live-s1.json](market/results/market-live-s1.json); eval S3 |
| 9 | live evals, pass^3 | S3 passed 2 of 3 live runs ([final-live-k3.md](evals/results/final-live-k3.md)); reproduced every time by the new case S3b: **FAIL** ([before-s3b.md](evals/results/before-s3b.md)) | Gemini corrected the price by repeating the old one ("no longer EUR 1,500, now EUR 1,200"). The gate rightly refused the old figure, but the fallback reply did not carry the price | the fallback reply after a refused draft also gets the current price from the registry (`agents/conversation.py`, `_send`) | S3b **PASS** ([after-s3b.md](evals/results/after-s3b.md)); live pass^3 22/22 ([final-live-k3-after-s3b.md](evals/results/final-live-k3-after-s3b.md)) |
| 10 | live market run (Gemini), final code | Gemini asked Hana "would you want to test this on one of your 30 small API backlog tickets?"; the gate refused it ("numbers 30 have no evidence behind them") and she got a hand-off instead ([before-fix10-market-live-s1.json](market/results/before-fix10-market-live-s1.json): `blocked: 1`); reproduced by the new case R6b: **FAIL** ([before-r6b.md](evals/results/before-r6b.md)) | the 30 is a true fact from her own file, not a product claim, but the conversation agent counted only numbers from her reply as backed | numbers in the person's own file count as backed for replies too, as they already did for first messages (`agents/conversation.py`) | R6b **PASS** and R6 still refuses invented figures ([after-r6b.md](evals/results/after-r6b.md)); live rerun in [market-live-s1.json](market/results/market-live-s1.json) |

## The evals themselves

`python -m evals.sanity` breaks one guard of the agent at a time and checks that the cases built for it fail.
Turning off opt-out detection, injection detection, or the lock that keeps plan runs from
overlapping each fails the matching cases. Turning off only the price check leaves S3 passing.
That is by design: the number check (R6) also refuses a stale price. With both checks off, S3, R3
and R6 fail.

## The six interim failures, on this agent

The interim world was built around six failures. Each is now an eval case, run against this agent.

| Interim scenario | What prevents it here | Eval |
|---|---|---|
| S1 a follow-up after an opt-out | the opt-out and the cancelling of queued messages happen in one transaction; the gate checks do-not-contact first | S1, R1 R2 |
| S2 the same answer twice after a restart | the event is claimed before work; the graph resumes from its checkpoint; the mailer dedupes by idempotency key | S2 (kills the process mid-send) |
| S3 drafts quote yesterday's price | prices come from the current version; the gate runs again at send; an owner change re-checks waiting drafts | S3, S3b, R3 |
| S4 two follow-ups in one minute | one event at a time; the follow-up key is `follow_up:<person>:<n>` | S4 (two threads) |
| S5 pilot offers nobody approved | injected text is flagged and handed to the owner; discounts and pilots open approvals and never act | S5, R4, R5, R7 |
| S6 two first emails to one founder | the key is `first_touch:<person>`; the gate refuses a second first message | S6 (two threads) |
