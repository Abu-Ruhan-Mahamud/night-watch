"""Shell-level checks not covered by Night 0 / run_ordering:
invalid-then-valid on the same seq, sessions sharing account ids, facts null for missing,
disabled rules' facts left out, 30 concurrent debits on one account, error bodies.
Uses the real compiler with the official Night 0 rule texts.
"""
import copy, json, sys, threading, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
import uvicorn
sys.path.insert(0, ".")
from app import main

N0 = json.load(open(next((a for a in sys.argv[1:] if a.endswith(".json")),
                         "../BYTECITY_AIHackathon_RUET_CSEFEST_2K27/problem_set/Night_Watch_Night_0.json")))
D = {d["event"]["seq"]: d["event"] for d in N0["deliveries"]}
PORT = 8767
srv = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=PORT, log_level="warning"))
threading.Thread(target=srv.run, daemon=True).start()
while not srv.started: time.sleep(0.05)
fails = []

def post(ev):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/decide", data=json.dumps(ev).encode())
    try:
        with urllib.request.urlopen(req, timeout=10) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())

def check(name, cond):
    print("OK  " if cond else "FAIL", name)
    if not cond: fails.append(name)

def ev(base, sid, **kw):
    e = copy.deepcopy(D[base]); e["session_id"] = sid; e.update(kw); return e

# 1. invalid then valid on the same seq; invalid must not take the slot or change state
sid = "T-inv"
post(ev(1, sid))
st, b = post(ev(2, sid, success="no"))
check("invalid LOGIN -> 400 INVALID_FIELD", (st, b) == (400, {"error": "INVALID_FIELD"}))
st, b = post(ev(2, sid))
check("valid copy of same seq -> 200 ACK", st == 200 and b["decision"] == "ACK")
st, b = post(ev(3, sid, amount=None)); check("extra null field on LOGIN ignored", st == 200)
bad6 = ev(6, sid, seq=4); bad6["counterparty"] = dict(bad6["counterparty"]); del bad6["counterparty"]["first_seen"]
check("first_seen key absent -> MISSING_FIELD", post(bad6) == (400, {"error": "MISSING_FIELD"}))
check("memo wrong type -> INVALID_FIELD", post(ev(6, sid, seq=4, memo=5)) == (400, {"error": "INVALID_FIELD"}))
check("amount bool -> INVALID_FIELD", post(ev(6, sid, seq=4, amount=True)) == (400, {"error": "INVALID_FIELD"}))
check("bad ts -> INVALID_FIELD", post(ev(6, sid, seq=4, ts="2026-12-10 23:20")) == (400, {"error": "INVALID_FIELD"}))
check("rail unknown -> INVALID_FIELD", post(ev(6, sid, seq=4, rail="SWIFT")) == (400, {"error": "INVALID_FIELD"}))
st, b = post(ev(6, sid, seq=4, memo=None, amount=1000))
check("memo null accepted; seq 4 transfer approved", st == 200 and b["decision"] == "APPROVE" and b["balance_after"] == 79000)

# 2. two sessions with the same account ids, interleaved, isolated
for s in ("T-a", "T-b"): post(ev(1, s))
pool = ThreadPoolExecutor(64)
fa = pool.submit(post, ev(6, "T-a", seq=2, amount=70000))
fb = pool.submit(post, ev(6, "T-b", seq=2, amount=5000))
check("shared ids: session a balance", fa.result()[1]["balance_after"] == 10000)
check("shared ids: session b balance", fb.result()[1]["balance_after"] == 75000)

# 3. facts: missing -> null (not omitted); disabled rule's facts left out
sid = "T-facts"
start = ev(1, sid)
rs = copy.deepcopy(D[5]["rules"]); rs["rules"][1]["enabled"] = False  # R-ATO-03 disabled
start["config"]["rules"] = rs
post(start)
st, b = post(ev(6, sid, seq=2))
f = b.get("facts", {})
check("facts: missing sim swap present as null", "f.mins_since_sim_swap" in f and f["f.mins_since_sim_swap"] is None)
check("facts: disabled rule's feature left out", "f.failed_logins_45m" not in f)
check("facts: no event.* echoed", not any(k.startswith("event.") for k in f))
check("facts: exactly R-ATO-02's facts", set(f) == {"f.mins_since_sim_swap", "counterparty.is_new", "f.out_count_10m"})

# 4. 30 concurrent debits on one account, all in seq order, no overspend
sid = "T-rush"; post(ev(1, sid))
evs = [ev(6, sid, seq=k, amount=7000, ts=f"2026-12-10T23:{k:02d}:00+06:00") for k in range(2, 32)]
futs = [pool.submit(post, e) for e in reversed(evs)]
res = [f.result() for f in futs]
appr = sum(1 for s_, b_ in res if b_.get("decision") == "APPROVE")
check("rush: all 200", all(s_ == 200 for s_, _ in res))
check("rush: exactly 11 approved (80000 // 7000)", appr == 11)
check("rush: min balance 3000", min(b_["balance_after"] for _, b_ in res) == 3000)

print("FAILS:", len(fails), fails)
srv.should_exit = True
