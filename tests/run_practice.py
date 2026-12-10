"""Run the unofficial practice suites (tests/practice/*.json) in-process with the real compiler.
usage: python -m tests.run_practice [suite.json ...] [--url BASE]
"""
import glob, json, sys, threading, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, ".")

args = [a for a in sys.argv[1:]]
BASE = None
if "--url" in args:
    BASE = args[args.index("--url") + 1]
files = [a for a in args if a.endswith(".json")] or sorted(glob.glob("tests/practice/*.json"))
if BASE is None:
    import uvicorn
    from app import main
    PORT = 8768
    srv = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started: time.sleep(0.05)
    BASE = f"http://127.0.0.1:{PORT}"
RUN = str(int(time.time()))

def post(ev):
    ev = dict(ev, session_id=ev["session_id"] + "-" + RUN) if isinstance(ev, dict) and "session_id" in ev else ev
    data = ev.encode() if isinstance(ev, str) else json.dumps(ev).encode()
    req = urllib.request.Request(BASE + "/decide", data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e: return e.code, json.loads(e.read())

LENIENT = "--strict" not in sys.argv


def strip(b):
    """Drop explanation. Unless --strict: treat absent facts as {} and drop null-valued facts,
    because some suites omit facts on money-in and omit missing facts, while the PDFs allow
    {} / omission on money-in and require null for missing facts (§8.2)."""
    if not isinstance(b, dict):
        return b
    b = {k: v for k, v in b.items() if k != "explanation"}
    if LENIENT and "balance_after" in b:
        b["facts"] = {k: v for k, v in (b.get("facts") or {}).items() if v is not None}
    return b

pool = ThreadPoolExecutor(32)
total = passed = 0
for f in files:
    suite = json.load(open(f))
    if "cases" not in suite:
        continue  # no-expectation sets (extra_*.json) are replayed by tests/replay_extra.py
    print("#", f)
    for case in suite["cases"]:
        reqs = {r["id"]: r for r in case["requests"]}
        for grp in case["delivery_schedule"]:
            if grp["mode"] == "parallel":
                futs = [(rid, pool.submit(post, reqs[rid]["event"])) for rid in grp["request_ids"]]
                results = [(rid, fu.result()) for rid, fu in futs]
            else:
                results = [(rid, post(reqs[rid]["event"])) for rid in grp["request_ids"]]
            for rid, (st, body) in results:
                exp = reqs[rid]["expected"]
                ok = st == exp["status"] and strip(body) == strip(exp["body"])
                total += 1; passed += ok
                if not ok:
                    print(f"FAIL {case['id']} / {rid}\n   got {st} {json.dumps(strip(body))}\n   exp {exp['status']} {json.dumps(strip(exp['body']))}")
print(f"PASSED {passed}/{total}")
