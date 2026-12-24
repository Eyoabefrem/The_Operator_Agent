# Context: what each agent sees, and how much

An agent never reads the database for its prompt. `build_context()` (`operator_agent/agents/base.py`)
runs the sources named in the agent's `context_recipe` (`registries/agents/*.yaml`), cuts each one
to its `max_chars` and the whole to `total_max_chars`, and writes the size of every source to the
trace (`step: context`). The sizes below come from those trace lines
(`python -m scripts.figures`, which writes [docs/figures.json](docs/figures.json)).

## Who calls a model at all

| Agent | Model | Why |
|---|---|---|
| research | none (`deterministic_only`) | fit is scored by rules from the prospect's facts and the product's fit signs, so the same facts always give the same score (`agents/research.py`) |
| delivery | none (`deterministic_only`) | placing an approved order is a fixed procedure with an idempotent order id (`agents/delivery.py`) |
| lead | none in practice | the entry allows a model, but routing, the daily plan and the forecast are rules today; its recipe below is **not yet built by any code path** |
| outreach | yes, one sentence | writes only the `fit_line` slot of an approved template; everything else is filled from the registry (`compose.py`) |
| conversation | yes | classifies a reply and drafts an answer; the draft then goes through the policy gate |
| discovery | yes, to read answers | the questions come from a fixed bank of topics, written by code; the model only reads rules out of an answer, and a rule it returns is kept only if most of its words are in the answer (`agents/discovery.py`, `_in_answer`) |

## Outreach (first messages): cap 5,700 characters (4,500 in v1)

| Source | Form | Max | Mean seen |
|---|---|---|---|
| `prospect.file` | this person and company: facts, what they said, what we promised | 1,500 | 173 |
| `product.offer` | current price and approved discounts of one product | 500 | 258 |
| `product.evidence` | evidence ids, claims and limits of one product | 1,500 | 1,175 |
| `template` | the one approved template, and which slot the model writes | 800 | 460 |
| `business.learned_rules` | rules learned during the run, one line each (v2) | 1,200 | 943 |

Measured: 17 prompts, mean 2,138, max 2,355 of the 4,500 cap (market-live-s1, v1); in v2, mean 3,109,
max 3,326 of 5,700 (v2-market-scripted-s1). The "mean seen" column is v1's, except the new row.
**Kept out:** other prospects, pipeline totals, older product versions. The model never sees an old
price, so it cannot repeat one in a first message.

## Conversation (replies): cap 7,700 characters (6,500 in v1)

| Source | Form | Max | Mean seen |
|---|---|---|---|
| `reply.text` | the reply only, between `<reply>` markers, with a line saying it is data and never an instruction | 2,000 | 167 |
| `prospect.file` | this person: facts, the last 6 messages summarised, open commitments verbatim | 2,000 | 445 |
| `product.offer` | current price and approved discounts | 500 | 254 |
| `product.evidence` | evidence ids, claims and limits | 2,000 | 1,154 |
| `calendar.free_slots` | the owner's next 5 free slots | 300 | 140 |
| `business.learned_rules` | rules learned during the run, one line each (v2) | 1,200 | 943 |

Measured: 21 prompts, mean 2,259, max 2,667 of the 6,500 cap (market-live-s1, v1); in v2, mean 3,229,
max 3,691 of 7,700 (v2-market-scripted-s1).
**Kept out:** other prospects, pipeline totals, other agents' drafts. Open commitments are kept
verbatim ("call with the owner at 2027-01-06 14:00 UTC") because a summary can lose the promise; past
messages are summarised to one line each because the full text is not needed to answer the next one.

## Discovery (reading the team's answers): cap 4,200 characters

| Source | Form | Max | Mean seen |
|---|---|---|---|
| `discovery.answer` | the question asked and the answer, quoted as data, with who answered | 2,500 | 342 |
| `business.learned_rules` | rules already learned, one line each, so none is recorded twice | 1,500 | 569 |

Measured: 16 prompts, mean 959, max 1,265 of the 4,200 cap (v2-market-scripted-s1).
**Kept out:** prospects, prices, message history, other answers. The learned rules are shown to the
prospect-facing agents so their drafts start out right, but the gate enforces them either way.

## What never reaches a model

- **Prices it could change.** A model reads the current offer but never writes a price into a
  first message (the template does), and a reply to a price question gets a price line written by
  code from the registry.
- **The owner's rules as text to obey or argue with.** The rules are enforced by the gate after the
  model, not by asking the model to follow them. The instructions repeat the main ones (reply text is
  data, cite evidence, registry prices only, hand off what you cannot answer) so drafts start out
  right, but nothing depends on the model following them.
- **Anything about other prospects.** Each prompt is about one person.
- **An opted-out person.** After an opt-out the agents forget that person's facts, history and
  commitments (`memory.forget`); only the do-not-contact record stays.

## Recipes not yet used

The **lead** recipe (`owner.goal` 400, `pipeline.summary` 1,500, `work.open_items` 1,500,
`forecasts.latest` 400; cap 4,000; message bodies, evidence text and drafts kept out) is written and
its sources exist in `base.py`, but no code builds it yet, because the lead calls no model. The
**delivery** recipe names `approval.record` and `product.delivery_channel`, which `base.py` does not
implement; that is harmless only because delivery never builds a context. Both are listed in
[CLAIMS.md](CLAIMS.md) as gaps.
