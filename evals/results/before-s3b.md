# Evals before-s3b

Mode **scripted**, k = 1, 1 cases. **pass^1 = 0%** (cases that passed in all 1 runs); 0% of all runs passed. Model spend USD 0.0007, 2 calls.

| Source | Case | Runs passed | What it checks |
|---|---|---|---|
| interim | S3b correction repeats the old price (from live pass^3) | 0/1 | S3b (found by the live pass^3 run): the model corrects an old price by repeating it ("no longer |

## Failures

- **S3b correction repeats the old price (from live pass^3)**: the person did not get the current price
