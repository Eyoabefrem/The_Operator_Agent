import os

# No test may call a live model: the free tier's daily quota is kept for the graded run.
# (importlib.reload of the server re-reads .env, so removing the key alone is not enough.)
os.environ["OA_NO_MODEL"] = "1"
