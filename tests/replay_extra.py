"""Replay no-expectation sets (tests/practice/extra_*.json) in seq order per session and print a compact
line per delivery for hand-checking. Also runs ooo / duplicate / mismatch variants on the first session.
usage: python -m tests.replay_extra [file.json ...]
"""
import glob, json, sys, threading, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
import uvicorn
sys.path.insert(0, ".")
from app import main
files = [a for a in sys.argv[1:] if a.endswith(".json")] or sorted(glob.glob("tests/practice/extra_*.json"))
PORT = 8769
srv = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=PORT, log_level="warning"))
threading.Thread(target=srv.run, daemon=True).start()
while not srv.started: time.sleep(0.05)

def post(ev, suffix):
    ev = dict(ev, session_id=ev["session_id"] + suffix)
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/decide", data=json.dumps(ev).encode())
    try:
        with urllib.request.urlopen(req, timeout=10) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())

def line(ev, st, b):
    t = ev["type"]; extra = ""
    if "amount" in ev: extra += f" amt={ev['amount']}"
    if t == "ANALYST_VERDICT": extra += f" ref={ev['ref_seq']} {ev['verdict']}"
    if st != 200 or b.get("decision") == "ACK":
        return f"  {ev['seq']:>3} {t:<15}{extra} -> {st} {b.get('error') or 'ACK'}"
    return (f"  {ev['seq']:>3} {t:<15}{extra} -> {b['decision']} {b['reason_codes']} {b['matched_rules']} "
            f"act={[a['account_id'] for a in b['actions']]} bal={b.get('balance_after')} facts={b.get('facts')}")

pool = ThreadPoolExecutor(8)
for f in files:
    d = json.load(open(f)); print("#", f)
    by = {}
    for dl in d["deliveries"]:
        by.setdefault(dl["event"]["session_id"], []).append(dl["event"])
    for sid, evs in by.items():
        evs.sort(key=lambda e: e["seq"]); print("##", sid)
        for e in evs:
            print(line(e, *post(e, "-base")))
    # variants on the first session: seq3 before seq2, identical duplicate, changed payload
    sid, evs = next(iter(by.items())); suf = "-var"
    post(evs[0], suf)
    f3 = pool.submit(post, evs[2], suf); time.sleep(0.05); f2 = pool.submit(post, evs[1], suf)
    print("## variant ooo:", f2.result()[0], f3.result()[0], "(both 200 expected, seq3 waited for seq2)")
    print("## variant dup seq2:", post(evs[1], suf))
    changed = dict(evs[1], received_at=evs[1]["received_at"]); changed["ts"] = evs[1]["ts"][:-9] + "59" + evs[1]["ts"][-7:] if False else evs[1]["ts"]
    changed = json.loads(json.dumps(evs[1])); changed.setdefault("customer", {})
    if "amount" in changed: changed["amount"] += 1
    else: changed["customer"]["home_geo"] = "ChangedCity"
    print("## variant mismatch seq2:", post(changed, suf))
srv.should_exit = True
