"""Replay Night 0 against the app in-process and compare status + body (explanation ignored).

usage: python -m tests.run_night0 [path/to/Night_Watch_Night_0.json] [--real-compiler]
Without --real-compiler, the stub compiler is fed the official translations of P-03 (Rule Language §1.7).
"""
import json, sys, threading, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor

import uvicorn

sys.path.insert(0, ".")
from app import rules, main  # noqa

P = next((a for a in sys.argv[1:] if a.endswith(".json")),
         "../BYTECITY_AIHackathon_RUET_CSEFEST_2K27/problem_set/Night_Watch_Night_0.json")
night = json.load(open(P))

ATO02 = {"when": {"all": [
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
    {"fact": "counterparty.is_new", "op": "eq", "value": True},
    {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
             {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]},
    "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True}, "stop": True}
ATO03 = {"when": {"all": [
    {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
    {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]},
    "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False}
if "--real-compiler" not in sys.argv and hasattr(rules, "TRANSLATIONS"):
    for d in night["deliveries"]:
        e = d["event"]
        rs = e.get("rules") or e.get("config", {}).get("rules")
        if rs:
            for r in rs["rules"]:
                rules.TRANSLATIONS[r["text"]] = ATO02 if r["id"] == "R-ATO-02" else ATO03

PORT = 8765
srv = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=PORT, log_level="warning"))
threading.Thread(target=srv.run, daemon=True).start()
while not srv.started:
    time.sleep(0.05)


def post(ev):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/decide", data=json.dumps(ev).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def strip(b):
    return {k: v for k, v in b.items() if k != "explanation"}


fails = 0
dl = night["deliveries"]
i = 0
pool = ThreadPoolExecutor(32)
while i < len(dl):
    if dl[i]["wave"] == "seq":
        batch = [dl[i]]; i += 1
    else:
        j = i
        while j < len(dl) and dl[j]["wave"] == dl[i]["wave"]:
            j += 1
        batch, i = dl[i:j], j
    futs = []
    for k, d in enumerate(batch):
        futs.append(pool.submit(post, d["event"]))
        if len(batch) > 1:
            time.sleep(0.05)
    for d, f in zip(batch, futs):
        st, body = f.result()
        ok = st == d["status"] and strip(body) == strip(d["body"])
        fails += not ok
        print("OK  " if ok else "FAIL", d["event"]["seq"], d["event"]["type"], st, json.dumps(body))
        if not ok:
            print("     expected", d["status"], json.dumps(d["body"]))

# extra checks: health, duplicate replay, mismatch, stale, validation
r = urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health"); print("health", r.status, r.read())
ev6 = next(d["event"] for d in dl if d["event"]["seq"] == 6)
print("dup seq6 ->", post(ev6)[0])
bad = dict(ev6, amount=1)
print("mismatch ->", post(bad))
print("unknown session ->", post(dict(ev6, session_id="nope")))
print("bad amount ->", post(dict(ev6, amount=-5)))
print("missing field ->", post({k: v for k, v in ev6.items() if k != "rail"}))
print("unknown type ->", post(dict(ev6, type="FOO")))
print("unknown acct ->", post(dict(ev6, seq=99, account_id="A-999")))
req = urllib.request.Request(f"http://127.0.0.1:{PORT}/decide", data=b"{nope", method="POST")
try:
    urllib.request.urlopen(req)
except urllib.error.HTTPError as e:
    print("malformed ->", e.code, e.read())
print("FAILS:", fails)
srv.should_exit = True
