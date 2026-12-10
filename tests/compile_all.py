import json, sys, time
sys.path.insert(0, "/mnt/project-files/nightwatch")
from app import rules
for f in sys.argv[1:]:
    d = json.load(open(f))
    for dl in d["deliveries"]:
        e = dl["event"]; rs = e.get("rules") or e.get("config", {}).get("rules")
        if not rs: continue
        t = time.time()
        try:
            c = rules.compile_ruleset(rs)
        except Exception as ex:
            print("COMPILE ERROR", e["session_id"], e["seq"], ex); continue
        ids = [r["id"] for r in rs["rules"]]
        print(f"== {e['session_id']} seq{e['seq']} {rs['version']} ({time.time()-t:.2f}s)")
        for r in rs["rules"]:
            print("  TEXT", r["id"], "en" if r["enabled"] else "DISABLED", r["priority"], ":", r["text"])
        print("  COMPILED:", json.dumps(c if isinstance(c, (dict, list)) else getattr(c, "__dict__", str(c)), default=str)[:3000])
