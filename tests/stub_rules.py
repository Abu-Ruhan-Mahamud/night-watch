"""Copy of the shell thread's STUB rule compiler/evaluator by the service-shell thread.
The "Compile English rules" thread replaces this file, keeping the same names:
  CompileError, compile_ruleset(ruleset), default_only(ruleset),
  evaluate(compiled, get_fact, event=None) -> {decision, reason_codes, matched_rules, freeze},
  facts_read(compiled) -> [keyword, ...]
The stub only understands rules that already carry a compiled form ("when"/"then"/"stop"),
or texts registered in TRANSLATIONS (used by the Night 0 test).
"""
import unicodedata

from app.facts_api import MISSING

TRANSLATIONS = {}  # text -> {"when", "then", "stop"}  (tests only)


class CompileError(Exception):
    pass


def compile_ruleset(rs):
    out = []
    for r in rs.get("rules", []):
        c = r if "when" in r else TRANSLATIONS.get(r.get("text"))
        if c is None:
            raise CompileError(r.get("id"))
        out.append({"id": r["id"], "priority": r["priority"], "enabled": r["enabled"],
                    "when": c["when"], "then": c["then"], "stop": c["stop"]})
    out.sort(key=lambda r: (r["priority"], r["id"]))
    return {"default": rs["default"], "rules": out}


def default_only(rs):
    return {"default": rs["default"], "rules": []}


def _get(get_fact, event, key):
    if key.startswith("event.") and event is not None:
        cur = event
        for p in key[6:].split("."):
            if not isinstance(cur, dict) or p not in cur or cur[p] is None:
                return MISSING
            cur = cur[p]
        return cur
    return get_fact(key)


def _num(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _same_type(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool)
    if _num(a) or _num(b):
        return _num(a) and _num(b)
    return type(a) is type(b)


def _leaf(c, get_fact, event):
    v = _get(get_fact, event, c["fact"])
    op, val = c["op"], c.get("value")
    if op == "is_missing":
        return v is MISSING or v is None
    if v is MISSING or v is None:
        return False
    if op in ("eq", "neq"):
        if not _same_type(v, val):
            return False
        return (v == val) if op == "eq" else (v != val)
    if op in ("gt", "gte", "lt", "lte"):
        if not (_num(v) and _num(val)):
            return False
        return {"gt": v > val, "gte": v >= val, "lt": v < val, "lte": v <= val}[op]
    if op in ("in", "not_in"):
        if not isinstance(val, list):
            return False
        hit = any(_same_type(v, x) and v == x for x in val)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(v, str) or not isinstance(val, list):
            return False
        n = lambda s: unicodedata.normalize("NFC", s).lower()
        return any(isinstance(x, str) and n(x) in n(v) for x in val)
    return False


def _cond(c, gf, ev):
    if "all" in c:
        return all(_cond(x, gf, ev) for x in c["all"])
    if "any" in c:
        return any(_cond(x, gf, ev) for x in c["any"])
    if "not" in c:
        return not _cond(c["not"], gf, ev)
    return _leaf(c, gf, ev)


RANK = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def evaluate(compiled, get_fact, event=None):
    matched = []
    for r in compiled["rules"]:
        if not r["enabled"]:
            continue
        if _cond(r["when"], get_fact, event):
            matched.append(r)
            if r["stop"]:
                break
    if not matched:
        d = compiled["default"]
        return {"decision": d["decision"], "reason_codes": [d["reason"]], "matched_rules": [], "freeze": False}
    # GUESS (stub): strictest decision wins; reasons of rules with that decision, in order, deduped.
    dec = max((r["then"]["decision"] for r in matched), key=RANK.get)
    codes = []
    for r in matched:
        if r["then"]["decision"] == dec and r["then"]["reason"] not in codes:
            codes.append(r["then"]["reason"])
    freeze = any(r["then"]["decision"] == "DECLINE" and r["then"].get("freeze") for r in matched)
    return {"decision": dec, "reason_codes": codes, "matched_rules": [r["id"] for r in matched], "freeze": freeze}


def facts_read(compiled):
    out = []

    def walk(c):
        if "all" in c or "any" in c:
            for x in c.get("all", c.get("any")):
                walk(x)
        elif "not" in c:
            walk(c["not"])
        elif not c["fact"].startswith("event.") and c["fact"] not in out:
            out.append(c["fact"])

    for r in compiled["rules"]:
        if r["enabled"]:
            walk(r["when"])
    return out
