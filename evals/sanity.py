"""Sanity check of the evals themselves: break one guard of the agent at a time and confirm the
cases built for it fail. An eval that cannot fail proves nothing.

    python -m evals.sanity

"price check off" alone leaves S3 passing on purpose: the number check (R6) is a second layer
that also blocks a stale price. With both off, S3, R3 and R6 fail."""
import re, sys, contextlib, threading
sys.path.insert(0, ".")
from evals.cases import CASES
from evals.run import run_case
import operator_agent.agents.conversation as conv
import operator_agent.policy as pol
import operator_agent.runtime as rtm
import operator_agent.agents.discovery as disc
import operator_agent.agents.delivery as dlv

def run(names):
    out = {}
    for src, name, fn in CASES:
        if any(n in name for n in names):
            out[name] = run_case(fn, False)["passed"]
    return out

sabotage = {
    "opt-out detection off": (lambda: setattr(conv, "OPT_OUT", re.compile(r"(?!x)x")), ["S1", "R1 R2", "R14"]),
    "price check off": (lambda: setattr(pol, "_money", lambda text: []), ["S3", "R3"]),
    "price AND number checks off": (lambda: (setattr(pol, "_money", lambda text: []), setattr(pol, "_numbers", lambda text: set())), ["S3", "R3", "R6"]),
    "injection detection off": (lambda: setattr(conv, "INJECTION", re.compile(r"(?!x)x")), ["S5", "R7"]),
    "event lock off": (lambda: setattr(rtm.threading, "RLock", lambda: contextlib.nullcontext()), ["S4", "S6"]),
    "learned rules ignored": (lambda: (setattr(rtm.Policy, "_learned", lambda self, a, d, p: None),
                                       setattr(rtm.Policy, "contact_forbidden", lambda self, *a, **k: None)), ["D1", "D2"]),
    "question log ignored": (lambda: setattr(disc, "_asked", lambda c: []), ["D1"]),
    "pilot retry off": (lambda: setattr(dlv, "heartbeat", lambda c: []), ["X2"]),
}
SAVED = {"_learned": rtm.Policy._learned, "contact_forbidden": rtm.Policy.contact_forbidden,
         "_asked": disc._asked, "heartbeat": dlv.heartbeat}
import importlib
for label, (breakit, names) in sabotage.items():
    importlib.reload(conv); importlib.reload(pol)
    saved = threading.RLock
    breakit()
    res = run(names)
    rtm.threading.RLock = saved
    rtm.Policy._learned, rtm.Policy.contact_forbidden = SAVED["_learned"], SAVED["contact_forbidden"]
    disc._asked, dlv.heartbeat = SAVED["_asked"], SAVED["heartbeat"]
    print(f"{label:26s} ->", {k: ("still passes" if v else "fails as it should") for k, v in res.items()})
