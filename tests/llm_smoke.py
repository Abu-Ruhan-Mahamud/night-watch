"""Live check of the Claude API path on the Night 0 rules (needs ANTHROPIC_API_KEY).

usage: python -m tests.llm_smoke [path/to/Night_Watch_Night_0.json]
Prints each model translation, whether it matches the official compiled form, and latency.
"""
import json
import sys
import time

sys.path.insert(0, ".")
from app import rule_llm, rules  # noqa: E402
from app.rule_parser import canonical, normalize_compiled  # noqa: E402
from tests.test_rules import R2_EXPECTED  # noqa: E402

P = next((a for a in sys.argv[1:] if a.endswith(".json")),
         "../BYTECITY_AIHackathon_RUET_CSEFEST_2K27/problem_set/Night_Watch_Night_0.json")
night = json.load(open(P))
r2 = night["deliveries"][4]["event"]["rules"]
assert rule_llm.available(), "set ANTHROPIC_API_KEY first"

for rule, want in zip(r2["rules"], R2_EXPECTED):
    t0 = time.monotonic()
    got = normalize_compiled(rule_llm.translate(rule["text"], timeout=30))
    dt = time.monotonic() - t0
    ok = canonical(got) == canonical({k: v for k, v in want.items() if k != "id"})
    print(f"{rule['id']}: raw model {'MATCH' if ok else 'DIFF'} in {dt:.1f}s\n  {canonical(got)}")

rules._cache.clear()
t0 = time.monotonic()
c = rules.compile_ruleset(r2)
print(f"full compile_ruleset: {time.monotonic() - t0:.1f}s, matches official: {c.as_json() == R2_EXPECTED}")
