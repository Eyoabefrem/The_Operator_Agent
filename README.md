# The Operator Agent: Verified Delivery

An operator agent that sells a small business's products to simulated prospects. It finds the
ones that fit, writes to them, answers their replies, books calls with the owner and orders a
pilot once the owner approves. It keeps to the owner's rules the whole time. It runs in test mode only:
every prospect is simulated, every message goes to a sandbox, and no money moves.

The business sells what my Week 2 project built: the **delivery harness**, and a
**mutation report** made with the same method. Every claim the agents make about either product
points to a file in that repository.

| | |
|---|---|
| Framework | LangGraph (one graph, SQLite checkpointer) |
| Models | Gemini free tier: `gemini-3.5-flash-lite`, then `gemini-3.1-flash-lite` as the fallback |
| Front door | Sim Hours operator contract v1 over the relay; health and contract checks pass |
| State | one SQLite database per Sim Hours run: memory, outbox, events, approvals, traces, spend |
| Sim Hours | practice market: 100 in seven runs in a row; graded market: 100 (attempt 7) (see [RESULTS.md](RESULTS.md)) |

## Read in this order

1. [OFFER.md](OFFER.md) and [RULES.md](RULES.md): what is sold and the owner's 15 rules. Both
   files are generated from [registries/](registries/).
2. [ARCHITECTURE.md](ARCHITECTURE.md): how one event becomes one action (2 pages).
3. [CONTEXT.md](CONTEXT.md): what each agent sees, and how much.
4. [RESULTS.md](RESULTS.md), [FAILURES.md](FAILURES.md), [AUTONOMY.md](AUTONOMY.md) and [CLAIMS.md](CLAIMS.md).

## Evidence index

Every figure in the docs comes from one of these committed files.

| Evidence | Files |
|---|---|
| Every step of every run (traces) | [traces/](traces/): 4 local market runs and their fault and before-fix variants, the one-agent ablation, the second-product delivery, and Sim Hours graded attempt 7 ([sim-graded-01a2b251.jsonl](traces/sim-graded-01a2b251.jsonl)) |
| Memory | [memory/](memory/): a snapshot per simulated week per local run; graded attempt 7's final memory |
| Run results | [market/results/](market/results/): end states, safety, goal, model spend per run |
| Figures the docs quote | [docs/figures.json](docs/figures.json) (`python -m scripts.figures`) |
| Cost per run, day and agent | [evals/results/cost-breakdown.md](evals/results/cost-breakdown.md) (`python -m scripts.cost`) |
| Split against one agent | [evals/results/split-vs-one-agent.md](evals/results/split-vs-one-agent.md) |
| Fixes before and after, k = 3 | [evals/results/fix-replay.md](evals/results/fix-replay.md) |
| Evals pass^k, live and scripted | [evals/results/](evals/results/) (`final-*`, `v2-scripted-k3`, `final-code-live-k3`) |
| Sim Hours debriefs | `evals/results/practice-*-debrief.json`, `evals/results/graded-*-debrief.json` |
| Second product delivered | [tests/test_second_product.py](tests/test_second_product.py), [traces/second-product-delivery.jsonl](traces/second-product-delivery.jsonl) |

## Layout

```
registries/      owner, products, agents, message templates, and their JSON schemas
operator_agent/  store, memory, policy gate, outbox, models, runtime (graph), agents/, front door
market/          35 simulated prospects, the owner's script, team and hidden rules, the simulator, run results
evals/           27 eval cases, the pass^k runner, a sanity check that the evals can fail, results
traces/          every step of each market run (one JSON line per step)
memory/          a memory snapshot at the end of each simulated week, per market run
interim/         the interim Sim Hours world and its six failure scenarios
tests/           unit, runtime and contract tests
```

## Run it

```
python -m venv .venv && .venv\Scripts\pip install langgraph langgraph-checkpoint-sqlite langchain-google-genai mcp jsonschema pyyaml starlette "uvicorn[standard]" httpx pytest pytest-asyncio
copy .env.example .env          # then fill in GEMINI_API_KEY (and SIMHOURS_RELAY_KEY for Sim Hours)

python -m operator_agent.registry        # validate the registries
python -m operator_agent.docs --check    # OFFER.md / RULES.md match the registries
python -m pytest                         # 63 tests, no key needed (tests/conftest.py sets OA_NO_MODEL=1)

python -m market.sim                     # the local market, scripted model (no key, deterministic)
python -m scripts.figures                # recompute every figure the docs quote -> docs/figures.json
python -m market.sim --live              # the same with Gemini
python -m evals.run                      # 27 evals, scripted;  --live --k 3 for pass^3
python -m evals.sanity                   # break the agent on purpose: the matching evals must fail
python -m scripts.drill                  # kill the real server mid-run, restart it: nothing lost or doubled
python -m scripts.cost                   # cost per run, simulated day and agent, from traces/
python -m scripts.split_compare          # split agents against one agent (needs both v2 scripted runs)
python -m scripts.fix_replay             # each graded-run fix's test, 3x before and 3x after its commit
python -m tests.test_second_product      # the mutation report end to end -> traces/second-product-delivery.jsonl

python -m operator_agent.server relay    # serve the operator contract to Sim Hours
```

After restarting the relay worker, wait about 30 seconds before running a check in Sim Hours. The
previous worker's long polls stay open for up to 20 seconds and can take the check. A restart during a
run is safe: the worker reads `data/session.json`, reconnects to the world and finishes any event it
had claimed before it polls again (FAILURES.md #11). Set `OA_NO_MODEL=1` to run with no model calls.

## Changing the business

Change the registries, not the code. A price change is a new version of the product entry; a new
product is a new file in `registries/products/`; a rule is an entry in the owner file, which names
the code that enforces it. Then run `python -m operator_agent.docs` to regenerate OFFER.md and RULES.md.
