"""Gap timeout + STALE_SEQ + concurrent sessions smoke test."""
import json, sys, threading, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
import uvicorn
sys.path.insert(0, ".")
from app import main

PORT = 8766
srv = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=PORT, log_level="warning"))
threading.Thread(target=srv.run, daemon=True).start()
while not srv.started: time.sleep(0.05)

def post(ev):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/decide", data=json.dumps(ev).encode())
    try:
        with urllib.request.urlopen(req, timeout=10) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())

cust = {"id": "C-1", "segment": "GENERAL", "age_band": "26-35", "account_age_days": 10,
        "last_active_days": 1, "avg_monthly_out": 1000, "home_geo": "Dhaka"}
def start(sid):
    return {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": "2026-12-10T22:00:00+06:00",
            "received_at": "2026-12-10T22:00:00+06:00",
            "config": {"night_start": "2026-12-10T22:00:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
                       "hold_capacity_per_hour": 1, "gap_timeout_ms": 1500,
                       "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}],
                       "rules": {"version": "x", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}}}
def bill(sid, seq, amt, minute):
    ts = f"2026-12-10T22:{minute:02d}:00+06:00"
    return {"session_id": sid, "seq": seq, "type": "BILL_PAY", "ts": ts, "received_at": ts, "customer": cust,
            "account_id": "A-1", "amount": amt, "biller_category": "GAS"}

pool = ThreadPoolExecutor(64)
print(post(start("G1")))
t = time.time(); f3 = pool.submit(post, bill("G1", 3, 300, 3))
print("seq3 (after gap):", f3.result(), round(time.time() - t, 2), "s")
print("late seq2:", post(bill("G1", 2, 200, 2)))
print("seq4 insufficient:", post(bill("G1", 4, 800, 4))[1]["reason_codes"])

# 20 sessions in parallel, each with 30 concurrent bills arriving shuffled
import random
def night(sid):
    post(start(sid))
    evs = [bill(sid, k, 100, k) for k in range(2, 32)]
    random.shuffle(evs)
    fs = [pool.submit(post, e) for e in evs]
    allr = [f.result() for f in fs]
    bad = [r for r in allr if r[0] != 200]
    if bad: print(sid, "errors", bad[:3], len(bad))
    res = sorted((r[1] for r in allr if r[0] == 200), key=lambda b: -b["balance_after"])
    appr = sum(r["decision"] == "APPROVE" for r in res)
    return appr, res[-1]["balance_after"]
t = time.time()
out = list(ThreadPoolExecutor(20).map(night, [f"N{i}" for i in range(20)]))
print("parallel nights (approved, final balance):", set(out), round(time.time() - t, 2), "s")
srv.should_exit = True
