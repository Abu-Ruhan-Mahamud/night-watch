"""Deterministic helpers for rule texts.

* extract_outcome: reads decision / reason / freeze / stop from the fixed outcome
  words of Rule Language 1.7. Used to check (and override) the model's outcome.
* check_numbers: every number said in the text must appear in the compiled rule.
* normalize_compiled: validates and cleans a compiled rule.
* fallback_parse: a pattern parser for common phrasings, used when the API is
  not available, as a tie-breaker, or when the model times out. It returns None
  rather than guess when any part is not recognised.
"""
from __future__ import annotations

import json
import re

from .rule_keywords import (
    DECISIONS, OPERATORS, REASONS, TABLE_FACTS, UNKNOWN_PREFIX, is_valid_fact_name,
)

# ---------------------------------------------------------------- outcome

_REASON_WORDS = [
    ("ACCOUNT_TAKEOVER", r"account[\s-]+takeover"),
    ("MULE_ACTIVITY", r"mule\s+activity"),
    ("SOCIAL_ENGINEERING_SCAM", r"social[\s-]+engineering\s+scam"),
    ("CARD_TESTING", r"card\s+testing"),
    ("DORMANT_REACTIVATION", r"dormant\s+reactivation"),
    ("NONE", r"no\s+fraud\s+reason"),
]
_DECISION_WORDS = [
    ("APPROVE", r"\bapprov(?:e|es|ed|ing)\b"),
    ("HOLD", r"\bhold(?:s|ing)?\b(?!\s+capacity)"),
    ("DECLINE", r"\bdeclin(?:e|es|ed|ing)\b"),
]


def _clean(text: str) -> str:
    return (text.replace("’", "'").replace("‘", "'")
            .replace("“", '"').replace("”", '"'))


def _strip_quoted(text: str) -> str:
    return re.sub(r'"[^"]*"', '""', text)


def extract_outcome(text: str) -> dict:
    """Return {"decision","reason","freeze","stop"}; a value is None when unclear."""
    t = _strip_quoted(_clean(text)).lower()
    decs = {m.upper().replace("APPROVE", "APPROVE") for m in re.findall(r"\b(approve|hold|decline)\s+it\b", t)}
    if not decs:
        decs = {d for d, rx in _DECISION_WORDS if re.search(rx, t)}
    reasons = {r for r, rx in _REASON_WORDS if re.search(rx, t)}
    freeze = bool(re.search(r"\bfreez(?:e|es|ing)\b", t))
    stop_yes = bool(re.search(r"(?:don't|do not|never|not)\s+check\s+any\s+(?:further|more|other)", t))
    stop_no = bool(re.search(r"keep\s+checking", t))
    return {
        "decision": decs.pop() if len(decs) == 1 else None,
        "reason": reasons.pop() if len(reasons) == 1 else None,
        "freeze": freeze,
        "stop": True if stop_yes and not stop_no else False if stop_no and not stop_yes else None,
    }


# ---------------------------------------------------------------- validation


class InvalidRule(ValueError):
    pass


def _norm_cond(c, depth=0):
    if depth > 12 or not isinstance(c, dict):
        raise InvalidRule("condition must be an object")
    keys = set(c)
    if keys == {"all"} or keys == {"any"}:
        k = next(iter(keys))
        if not isinstance(c[k], list):
            raise InvalidRule(f"{k} must be a list")
        return {k: [_norm_cond(x, depth + 1) for x in c[k]]}
    if keys == {"not"}:
        return {"not": _norm_cond(c["not"], depth + 1)}
    if "fact" in c and "op" in c:
        fact, op, val = c["fact"], c["op"], c.get("value")
        if op not in OPERATORS:
            raise InvalidRule(f"unknown operator {op!r}")
        if not isinstance(fact, str):
            raise InvalidRule("fact must be a string")
        if not is_valid_fact_name(fact):
            # f.*, txn.*, account.*, counterparty.* outside the table: the text named
            # something undefined (e.g. a window the table lacks). It reads as missing.
            if re.match(r"^(f|txn|account|counterparty)\.", fact):
                fact = UNKNOWN_PREFIX + fact
            else:
                raise InvalidRule(f"unknown fact {fact!r}")
        if op in ("in", "not_in") and not isinstance(val, list):
            raise InvalidRule(f"{op} needs an array value")
        if op == "contains_any" and not isinstance(val, list):
            raise InvalidRule("contains_any needs an array value")
        if op == "is_missing":
            val = None
        return {"fact": fact, "op": op, "value": val}
    raise InvalidRule(f"bad condition keys {sorted(keys)}")


def normalize_compiled(obj: dict) -> dict:
    if not isinstance(obj, dict):
        raise InvalidRule("rule must be an object")
    when = _norm_cond(obj.get("when"))
    then = obj.get("then") or {}
    dec, reason = then.get("decision"), then.get("reason", "NONE")
    if dec not in DECISIONS:
        raise InvalidRule(f"bad decision {dec!r}")
    if reason not in REASONS:
        raise InvalidRule(f"bad reason {reason!r}")
    freeze = then.get("freeze") is True and dec == "DECLINE"
    stop = obj.get("stop")
    if not isinstance(stop, bool):
        raise InvalidRule("stop must be a boolean")
    return {"when": when, "then": {"decision": dec, "reason": reason, "freeze": freeze}, "stop": stop}


def _walk_values(c, nums, strs, names):
    if "all" in c or "any" in c:
        for x in c.get("all", c.get("any", [])):
            _walk_values(x, nums, strs, names)
    elif "not" in c:
        _walk_values(c["not"], nums, strs, names)
    else:
        names.append(c["fact"])
        vals = c["value"] if isinstance(c["value"], list) else [c["value"]]
        for v in vals:
            if isinstance(v, bool) or v is None:
                continue
            if isinstance(v, (int, float)):
                nums.append(int(v))
            elif isinstance(v, str):
                strs.append(v)


_FEATURE_CONSTS = {"f.dev_big_60m": (10000,), "f.small_card_10m": (100,)}


def check_numbers(text: str, compiled: dict) -> list[str]:
    """Problems found by comparing the numbers and quoted strings of text and rule."""
    t = _clean(text)
    problems = []
    nums, strs, names = [], [], []
    _walk_values(compiled["when"], nums, strs, names)
    quoted = re.findall(r'"([^"]*)"', t)
    bare = _strip_quoted(t)
    said = [int(x) for x in re.findall(r"(?<![\w.])-?\d+(?![\d])", bare)]
    name_nums = [int(x) for n in names for x in re.findall(r"\d+", n)]
    name_nums += [c for n in names for c in _FEATURE_CONSTS.get(n, ())]
    str_blob = " ".join(strs)
    for n in said:
        if n not in nums and n not in name_nums and str(n) not in str_blob:
            problems.append(f"the number {n} in the text is not used")
    for n in nums:
        if n not in said and str(n) not in " ".join(quoted):
            problems.append(f"the number {n} is not in the text")
    for s in strs:
        if s not in quoted and not re.fullmatch(r"[A-Z0-9_+\-]+", s):
            problems.append(f"the string {s!r} is not quoted in the text")
    for q in quoted:
        if q not in strs and str(q) not in [str(x) for x in nums]:
            problems.append(f"the quoted value {q!r} is not used")
    return problems


def canonical(compiled: dict) -> str:
    return json.dumps(compiled, sort_keys=True, ensure_ascii=False)


# ---------------------------------------------------------------- fallback parser

from .rule_fallback import parse_condition  # noqa: E402


def fallback_parse(text: str) -> dict | None:
    """Best-effort deterministic compile. None if any part is not understood."""
    try:
        out = extract_outcome(text)
        if None in (out["decision"], out["reason"], out["stop"]):
            return None
        when = parse_condition(_clean(text))
        if when is None:
            return None
        rule = normalize_compiled({
            "when": when,
            "then": {"decision": out["decision"], "reason": out["reason"], "freeze": out["freeze"]},
            "stop": out["stop"],
        })
        if check_numbers(text, rule):
            return None
        return rule
    except Exception:  # never let the fallback break a request
        return None
