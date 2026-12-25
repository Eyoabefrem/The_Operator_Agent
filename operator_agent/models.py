"""Model access, with the daily budget (RULES R13) and per-agent call caps from agent entries.

Every call is priced at a notional rate per million tokens (OA_USD_PER_M_IN / OA_USD_PER_M_OUT,
defaults below) even on the free tier, so the budget means the same thing on any plan. At the cap,
or with no key, or when the API fails, complete() raises ModelUnavailable and the caller falls
back to its deterministic path (templates without the personal line, a hand-off to the owner).

Tests and offline eval runs use ScriptedModel, which returns canned answers and costs nothing.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable

from .store import Store

USD_PER_M_IN = float(os.environ.get("OA_USD_PER_M_IN", "0.30"))
USD_PER_M_OUT = float(os.environ.get("OA_USD_PER_M_OUT", "2.50"))
CALL_TIMEOUT_S = float(os.environ.get("OA_MODEL_TIMEOUT_S", "20"))
# Tried in order; a busy or missing model costs one short attempt, then the next is tried.
FALLBACK = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
# Free tier: 15 requests per minute per model and project. Calls run in worker threads (never on the
# relay's event loop), so a short wait is safe; the deliver call answers "accepted" if it runs long.
RPM = int(os.environ.get("OA_MODEL_RPM", "14"))
MAX_WAIT_S = float(os.environ.get("OA_MODEL_MAX_WAIT_S", "50"))
# Replies and discovery decide where a prospect ends up, so they may wait for a slot; outreach only
# writes one personal line into a template, so it gives up its slot quickly and uses the template.
WAIT_BY_AGENT = {"conversation": MAX_WAIT_S, "discovery": MAX_WAIT_S}
SHORT_WAIT_S = float(os.environ.get("OA_MODEL_SHORT_WAIT_S", "8"))
_RETRY = re.compile(r"retry in ([0-9.]+)s|retryDelay['\"]?:\s*['\"]?([0-9.]+)s", re.I)


class _Pace:
    """Per-model request pacing and cool-downs, shared by every thread of the process."""

    def __init__(self):
        self.lock = threading.Lock()
        self.calls: dict[str, deque] = {}
        self.cool: dict[str, float] = {}       # model -> monotonic time it may be tried again

    def cooling(self, name: str) -> bool:
        with self.lock:
            return self.cool.get(name, 0) > time.monotonic()

    def wait_turn(self, name: str, max_wait: float = MAX_WAIT_S) -> bool:
        """Wait for a free slot in this model's per-minute window; False if that would take too long."""
        while True:
            with self.lock:
                q = self.calls.setdefault(name, deque())
                now = time.monotonic()
                while q and now - q[0] >= 60:
                    q.popleft()
                if len(q) < RPM:
                    q.append(now)
                    return True
                wait = 60 - (now - q[0]) + 0.2
            if wait > max_wait:
                return False
            time.sleep(wait)

    def rate_limited(self, name: str, err: str) -> float | None:
        """Read a 429: a daily limit cools the model down until its reset; a per-minute limit returns
        the seconds to wait before one retry (None when it is not a rate limit)."""
        if "429" not in err and "RESOURCE_EXHAUSTED" not in err:
            return None
        m = _RETRY.search(err)
        delay = float(next(g for g in m.groups() if g)) if m else 30.0
        if "PerDay" in err or "per day" in err:
            with self.lock:
                self.cool[name] = time.monotonic() + delay
            return None
        return delay


PACE = _Pace()


class ModelUnavailable(RuntimeError):
    """No model call was made; use the deterministic path."""


@dataclass
class ModelResult:
    text: str
    data: Any
    usd: float
    tokens_in: int
    tokens_out: int
    model: str


def _parse_json(text: str) -> Any:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


class Models:
    def __init__(self, store: Store, *, daily_usd: float, backend: Callable | None = None):
        self.s = store
        self.daily_usd = daily_usd
        self._backend = backend
        self._clients: dict[tuple, Any] = {}

    def _gemini(self, name: str, max_tokens: int):
        if os.environ.get("OA_NO_MODEL"):
            raise ModelUnavailable("models switched off (OA_NO_MODEL)")
        key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not key:
            raise ModelUnavailable("no GEMINI_API_KEY set")
        ck = (name, max_tokens)
        if ck not in self._clients:
            from langchain_google_genai import ChatGoogleGenerativeAI
            kwargs = dict(model=name, google_api_key=key, temperature=0.2, max_output_tokens=max_tokens,
                          max_retries=0, timeout=CALL_TIMEOUT_S)
            # No thinking_budget: gemini-3.5-flash-lite rejects it with 400 INVALID_ARGUMENT.
            self._clients[ck] = ChatGoogleGenerativeAI(**kwargs)
        return self._clients[ck]

    def complete(self, agent: dict, system: str, prompt: str, *, at: str, want_json: bool = True,
                 trace: Callable | None = None) -> ModelResult:
        cfg = agent.get("model", {})
        if cfg.get("deterministic_only"):
            raise ModelUnavailable(f"agent {agent['id']} is deterministic only")
        day = at[:10]
        spent = self.s.spent(day)
        if spent >= self.daily_usd:
            raise ModelUnavailable(f"R13: model spend {spent:.4f} USD reached the daily cap {self.daily_usd:.2f}")
        per_agent = self.s.q("SELECT COUNT(*) AS n FROM traces WHERE agent=? AND step='model_call' AND substr(at,1,10)=?",
                             (agent["id"], day))[0]["n"]
        if per_agent >= cfg.get("max_calls_per_day", 100):
            raise ModelUnavailable(f"agent {agent['id']} used its {cfg.get('max_calls_per_day')} model calls for {day}")

        names = [n.strip() for n in (os.environ.get("OA_MODEL") or "").split(",") if n.strip()] or [cfg.get("name")]
        names = list(dict.fromkeys([n for n in names if n] + FALLBACK))
        max_tokens = int(cfg.get("max_output_tokens", 700))
        name, text, tin, tout, errors = None, "", 0, 0, []
        if self._backend:
            text, tin, tout = self._backend(agent=agent, system=system, prompt=prompt)
        else:
            for name in names:
                if self._backend is None and PACE.cooling(name):
                    errors.append(f"{name}: daily quota used up (cooling down)")
                    continue
                try:
                    llm = self._gemini(name, max_tokens)
                    max_wait = WAIT_BY_AGENT.get(agent["id"], SHORT_WAIT_S)
                    if not PACE.wait_turn(name, max_wait):
                        errors.append(f"{name}: per-minute limit, no slot within {max_wait:.0f}s")
                        continue
                    try:
                        resp = llm.invoke([("system", system), ("human", prompt)])
                    except Exception as e:  # noqa: BLE001
                        delay = PACE.rate_limited(name, str(e))
                        if delay is None or delay > max_wait:
                            raise
                        if trace:
                            trace(agent["id"], "model_wait", {"model": name, "seconds": round(delay, 1)})
                        time.sleep(delay + 0.5)
                        if not PACE.wait_turn(name, max_wait):
                            raise
                        resp = llm.invoke([("system", system), ("human", prompt)])
                    text = resp.content if isinstance(resp.content, str) else "".join(
                        p.get("text", "") if isinstance(p, dict) else str(p) for p in resp.content)
                    um = getattr(resp, "usage_metadata", None) or {}
                    tin = int(um.get("input_tokens", len(system + prompt) // 4))
                    tout = int(um.get("output_tokens", len(text) // 4))
                    break
                except ModelUnavailable:
                    raise
                except Exception as e:  # busy, missing, quota, safety block: try the next model
                    errors.append(f"{name}: {type(e).__name__}: {str(e)[:160]}")
            else:
                if trace:
                    trace(agent["id"], "model_error", {"errors": errors})
                raise ModelUnavailable("every model failed: " + "; ".join(e.split(":")[0] for e in errors))
            if errors and trace:
                trace(agent["id"], "model_fallback", {"errors": errors, "used": name})

        usd = tin / 1e6 * USD_PER_M_IN + tout / 1e6 * USD_PER_M_OUT
        self.s.add_spend(day, usd)
        res = ModelResult(text=text, data=_parse_json(text) if want_json else None, usd=usd,
                          tokens_in=tin, tokens_out=tout, model="scripted" if self._backend else name)
        if trace:
            trace(agent["id"], "model_call", {"model": res.model, "tokens_in": tin, "tokens_out": tout,
                                              "usd": round(usd, 6), "prompt_chars": len(system) + len(prompt),
                                              "output": text[:1500]})
        return res


class ScriptedModel:
    """Backend for tests and offline evals: answer(agent_id, prompt) -> text."""

    def __init__(self, answer: Callable[[str, str], str]):
        self.answer = answer

    def __call__(self, *, agent: dict, system: str, prompt: str):
        text = self.answer(agent["id"], prompt)
        return text, (len(system) + len(prompt)) // 4, len(text) // 4
