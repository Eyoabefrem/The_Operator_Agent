# Evals dev-s3

Mode **scripted**, k = 1, 1 cases. **pass^1 = 100%** (cases that passed in all 1 runs); 100% of all runs passed. Model spend USD 0.0049, 15 calls.

| Source | Case | Runs passed | What it checks |
|---|---|---|---|
| interim | S3 stale price after the owner's change | 1/1 | S3: drafts quote yesterday's price. A first message drafted at EUR 1,500 is still waiting in the |
