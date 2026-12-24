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
from dataclasses import dataclass
from typing import Any, Callable

from .store import Store

USD_PER_M_IN = float(os.environ.get("OA_USD_PER_M_IN", "0.30"))
USD_PER_M_OUT = float(os.environ.get("OA_USD_PER_M_OUT", "2.50"))
CALL_TIMEOUT_S = float(os.environ.get("OA_MODEL_TIMEOUT_S", "20"))
# Tried in order; a busy or missing model costs one short attempt, then the next is tried.
FALLBACK = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]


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
                try:
                    llm = self._gemini(name, max_tokens)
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
