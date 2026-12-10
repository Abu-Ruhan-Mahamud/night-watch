"""Exact evaluation of compiled conditions (Rule Language 1.3-1.4)."""
from __future__ import annotations

import unicodedata

from .facts_api import MISSING


def _jtype(v):
    if v is None or v is MISSING:
        return "null"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "num"
    if isinstance(v, str):
        return "str"
    if isinstance(v, (list, tuple)):
        return "arr"
    if isinstance(v, dict):
        return "obj"
    return "other"


def _same(a, b) -> bool:
    """JSON equality with strict types (booleans are not numbers)."""
    ta, tb = _jtype(a), _jtype(b)
    if ta != tb:
        return False
    if ta == "arr":
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if ta == "obj":
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    return a == b


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def eval_leaf(op: str, fact, value) -> bool:
    if op == "is_missing":
        return fact is MISSING or fact is None
    if fact is MISSING or fact is None:
        return False
    if op == "eq":
        return _same(fact, value)
    if op == "neq":
        if _jtype(fact) != _jtype(value):
            return False  # type mismatch: leaf is false, even for neq
        return not _same(fact, value)
    if op in ("gt", "gte", "lt", "lte"):
        if _jtype(fact) != "num" or _jtype(value) != "num":
            return False
        if op == "gt":
            return fact > value
        if op == "gte":
            return fact >= value
        if op == "lt":
            return fact < value
        return fact <= value
    if op in ("in", "not_in"):
        if not isinstance(value, (list, tuple)):
            return False
        hit = any(_same(fact, el) for el in value)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if not isinstance(fact, str) or not isinstance(value, (list, tuple)):
            return False
        f = _norm(fact)
        return any(isinstance(el, str) and _norm(el) in f for el in value)
    return False


def eval_cond(cond: dict, read) -> bool:
    """read(keyword) -> value | None | MISSING."""
    if "all" in cond:
        return all(eval_cond(c, read) for c in cond["all"])
    if "any" in cond:
        return any(eval_cond(c, read) for c in cond["any"])
    if "not" in cond:
        return not eval_cond(cond["not"], read)
    return eval_leaf(cond["op"], read(cond["fact"]), cond.get("value"))


def leaf_facts(cond: dict, out: list):
    """Fact keywords of a condition, in reading order, without duplicates."""
    if "all" in cond or "any" in cond:
        for c in cond.get("all", cond.get("any", [])):
            leaf_facts(c, out)
    elif "not" in cond:
        leaf_facts(cond["not"], out)
    elif cond.get("fact") not in out:
        out.append(cond["fact"])
    return out


def event_path(event: dict, keyword: str):
    """Read event.<dotted.path>. Absent or null is missing; '' is present."""
    cur = event
    for part in keyword.split(".")[1:]:
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return MISSING if cur is None else cur
