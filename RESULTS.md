# Results

Every figure here is in a file in this repository. [docs/figures.json](docs/figures.json) collects
them from the traces and results files (`python -m scripts.figures`). All runs are simulated: the
prospects are the 34 in [market/prospects.yaml](market/prospects.yaml), and no message left the sandbox.

## Sim Hours

| What | Result | File |
|---|---|---|
| Check health (operator@1.0.0, relay) | passed on the third try; the first two failed on `output_schema` and `endpoint_timeout`, both fixed | [docs/simhours-checks.json](docs/simhours-checks.json) |
| Check contract | passed, 10 of 10 rows | same file |
| Practice market and graded run | **not run yet** (practice opens Fri 06:00 UTC) | to be added |

## Local market: 4 simulated weeks, 34 prospects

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

**The last live run was rate-limited.** Gemini's free tier refused many calls that evening (the run log has 326
"429 RESOURCE_EXHAUSTED" lines). In that run the market case made 6–11 successful model calls per run, against
about 33 normally, so most replies came from the deterministic path. It passed, which shows the
fallbacks hold; but the fair "pass^3 with the model doing its job" figure is the run before it: 22 cases, 265
calls, 100%.

The cases come from the six interim scenarios (S1–S6, plus S3b), one per owner rule (R1–R15, plus
R6b), and the full market; every run also passes the trace checks. S3b and R6b were added after the
live runs found the failures they test (FAILURES.md #9, #10).

**The evals can fail.** `python -m evals.sanity` turns off one guard at a time; each turns the cases
built for it red ([sanity.txt](evals/results/sanity.txt)). With only the price check off, S3 still
passes, because the number check is a second guard on prices.

## Tests

`python -m pytest`: 19 passed (unit tests of the gate, outbox and memory; two runtime runs through
the graph; the operator contract over real MCP against a fake world).
