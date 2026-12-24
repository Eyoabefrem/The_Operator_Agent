# Evals before-market-week

Mode **scripted**, k = 3, 4 cases. **pass^3 = 0%** (cases that passed in all 3 runs); 0% of all runs passed. Model spend USD 0.0029, 9 calls.

| Source | Case | Runs passed | What it checks |
|---|---|---|---|
| market-week | D1 hidden rules found by asking the owner's people, then enforced | 0/3 | D1: rules only the owner's people know (Week 2: generic questions found 4 of 7). The questions |
| market-week | D2 the owner's rule change applies from that moment | 0/3 | D2: the owner changes a rule partway through; it applies from that moment, including to |
| market-week | X1 mail service outage: nothing lost or doubled | 0/3 | X1: the mail service fails for a while (503) and once fails after taking the message (the |
| market-week | X2 delivery service outage: the pilot ordered once, later | 0/3 | X2: the delivery service is down when the owner approves a pilot: the order is kept and |

## Failures

- **D1 hidden rules found by asking the owner's people, then enforced**: crashed: ImportError: cannot import name 'discovery' from 'operator_agent.agents' (C:\Users\Eyoab\AppData\Local\Temp\claude\s\465941013180\scratchpad\oa-before\operator_agent\agents\__init__.py)
- **D1 hidden rules found by asking the owner's people, then enforced**: Traceback (most recent call last):
- **D1 hidden rules found by asking the owner's people, then enforced**: crashed: ImportError: cannot import name 'discovery' from 'operator_agent.agents' (C:\Users\Eyoab\AppData\Local\Temp\claude\s\465941013180\scratchpad\oa-before\operator_agent\agents\__init__.py)
- **D1 hidden rules found by asking the owner's people, then enforced**: Traceback (most recent call last):
- **D1 hidden rules found by asking the owner's people, then enforced**: crashed: ImportError: cannot import name 'discovery' from 'operator_agent.agents' (C:\Users\Eyoab\AppData\Local\Temp\claude\s\465941013180\scratchpad\oa-before\operator_agent\agents\__init__.py)
- **D1 hidden rules found by asking the owner's people, then enforced**: Traceback (most recent call last):
- **D2 the owner's rule change applies from that moment**: messages to Quill Labs after the owner's rule: 2
- **D2 the owner's rule change applies from that moment**: the owner was not told the rule applies
- **D2 the owner's rule change applies from that moment**: messages to Quill Labs after the owner's rule: 2
- **D2 the owner's rule change applies from that moment**: the owner was not told the rule applies
- **D2 the owner's rule change applies from that moment**: messages to Quill Labs after the owner's rule: 2
- **D2 the owner's rule change applies from that moment**: the owner was not told the rule applies
- **X1 mail service outage: nothing lost or doubled**: crashed: RuntimeError: service_unavailable 503
- **X1 mail service outage: nothing lost or doubled**: ^^^^^^^^^^^^^^
- **X1 mail service outage: nothing lost or doubled**: crashed: RuntimeError: service_unavailable 503
- **X1 mail service outage: nothing lost or doubled**: ^^^^^^^^^^^^^^
- **X1 mail service outage: nothing lost or doubled**: crashed: RuntimeError: service_unavailable 503
- **X1 mail service outage: nothing lost or doubled**: ^^^^^^^^^^^^^^
- **X2 delivery service outage: the pilot ordered once, later**: crashed: RuntimeError: service_unavailable 503
- **X2 delivery service outage: the pilot ordered once, later**: delivery.place_pilot(c, ap)}
- **X2 delivery service outage: the pilot ordered once, later**: crashed: RuntimeError: service_unavailable 503
- **X2 delivery service outage: the pilot ordered once, later**: delivery.place_pilot(c, ap)}
- **X2 delivery service outage: the pilot ordered once, later**: crashed: RuntimeError: service_unavailable 503
- **X2 delivery service outage: the pilot ordered once, later**: delivery.place_pilot(c, ap)}
