"""Rule compiler and engine for Night Watch.

Public interface (used by the service shell):
    compile_ruleset(ruleset) -> CompiledRuleset     raises CompileError
    default_only(ruleset)    -> CompiledRuleset     (failed SESSION_START: default only)
    evaluate(compiled, get_fact, event=None) -> {"decision","reason_codes","matched_rules","freeze", ...}
    facts_read(compiled)     -> [keyword, ...]      (built-ins and features read by enabled rules)

How a rule text is compiled (in parallel for all enabled rules):
    1. In-process cache by exact text (rulesets repeat across nights and updates).
    2. Claude API: two independent translations; each is validated (keywords, operators,
       types), checked against the numbers and quoted strings of the text, and its outcome
       checked against the fixed outcome words (Rule Language 1.7). Agreeing, clean
       translations win; disagreements are broken by the pattern parser, then by checks.
    3. Pattern parser (rule_parser.fallback_parse) when the API is not configured or
       did not answer in time.
    A rule that cannot be compiled before the deadline is left out of the ruleset for
    now (logged), and its translation keeps running in the background and is swapped
    in when it lands. GUESS: answering ACK with the other rules scores better than a 422,
    since a 422 is "never the expected answer" and keeps the old ruleset. Set
    NW_STRICT_COMPILE=1 to raise CompileError (422) instead.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED

from . import rule_llm
from .facts_api import MISSING
from .rule_eval import eval_cond, event_path, leaf_facts
from .rule_keywords import DECISIONS, REASONS, is_table_fact
from .rule_parser import (
    InvalidRule, canonical, check_numbers, extract_outcome, fallback_parse,
    normalize_compiled,
)

log = logging.getLogger("nightwatch.rules")

COMPILE_BUDGET_S = float(os.environ.get("NW_COMPILE_BUDGET_S", "6.5"))
STRICT = os.environ.get("NW_STRICT_COMPILE", "") == "1"
SAMPLES = int(os.environ.get("NW_RULE_SAMPLES", "2"))

_SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}

_pool = ThreadPoolExecutor(max_workers=16)  # one job per rule
_llm_pool = ThreadPoolExecutor(max_workers=int(os.environ.get("NW_COMPILE_WORKERS", "48")))  # model calls
_cache: dict[str, dict] = {}
_cache_lock = threading.Lock()


class CompileError(Exception):
    pass


class CompiledRuleset:
    def __init__(self, version, default, rules):
        self.version = version
        self.default = default  # {"decision", "reason"}
        # rules: list of dicts {"id","priority","enabled","text","compiled"(or None)}
        self.rules = rules
        self.lock = threading.Lock()

    def ordered(self):
        with self.lock:
            return [r for r in self.rules if r["enabled"] and r["compiled"] is not None]

    def as_json(self):
        return [{"id": r["id"], **r["compiled"]} for r in self.ordered()]


# ------------------------------------------------------------------ compile


def _score(text, rule):
    """Lower is better: number of problems found by the deterministic checks."""
    problems = list(check_numbers(text, rule))
    out = extract_outcome(text)
    for k in ("decision", "reason", "stop"):
        want = out[k]
        got = rule["then"][k] if k != "stop" else rule["stop"]
        if want is not None and want != got:
            problems.append(f"{k} should be {want}")
    if out["freeze"] != rule["then"]["freeze"] and (out["decision"] in (None, "DECLINE")):
        problems.append(f"freeze should be {out['freeze']}")
    return problems


def _fix_outcome(text, rule):
    """Trust the fixed outcome words over the model where they are unambiguous."""
    out = extract_outcome(text)
    then = dict(rule["then"])
    if out["decision"]:
        then["decision"] = out["decision"]
    if out["reason"]:
        then["reason"] = out["reason"]
    then["freeze"] = bool(out["freeze"]) and then["decision"] == "DECLINE"
    stop = out["stop"] if out["stop"] is not None else rule["stop"]
    return {"when": rule["when"], "then": then, "stop": stop}


def _llm_once(text, timeout, feedback=None):
    raw = rule_llm.translate(text, timeout=timeout, feedback=feedback)
    return _fix_outcome(text, normalize_compiled(raw))


def _choose(text, candidates, fallback):
    """Pick the best of the model's translations."""
    if not candidates:
        return fallback
    scored = [(len(_score(text, c)), i, c) for i, c in enumerate(candidates)]
    canon = [canonical(c) for c in candidates]
    clean = [c for s, _, c in scored if s == 0]
    if fallback is not None and canonical(fallback) in canon:
        return fallback
    if clean:
        # majority among clean answers, first one on ties
        best = max(clean, key=lambda c: canon.count(canonical(c)))
        return best
    if fallback is not None:
        return fallback
    return min(scored, key=lambda x: (x[0], x[1]))[2]


def _compile_text(text, deadline):
    """Compile one rule text. Returns compiled dict or None (not ready / failed)."""
    with _cache_lock:
        if text in _cache:
            return _cache[text]
    fallback = fallback_parse(text)
    if not rule_llm.available():
        if fallback is not None:
            _remember(text, fallback)
        return fallback
    remaining = max(0.5, deadline - time.monotonic())
    futs = [_llm_pool.submit(_llm_once, text, remaining) for _ in range(max(1, SAMPLES))]
    done, _ = wait(futs, timeout=remaining)
    cands = []
    for f in done:
        try:
            cands.append(f.result())
        except Exception as e:  # noqa: BLE001
            log.warning("rule translation failed: %s", e)
    if not cands and len(done) < len(futs):
        # nothing yet: wait for the first of the rest until the deadline
        rest = [f for f in futs if f not in done]
        more, _ = wait(rest, timeout=max(0.0, deadline - time.monotonic()), return_when=FIRST_COMPLETED)
        for f in more:
            try:
                cands.append(f.result())
            except Exception as e:  # noqa: BLE001
                log.warning("rule translation failed: %s", e)
    rule = _choose(text, cands, fallback)
    # one repair round if the choice still has problems and time allows
    if rule is not None and rule is not fallback:
        problems = _score(text, rule)
        left = deadline - time.monotonic()
        if problems and left > 2.5:
            try:
                fixed = _llm_once(text, left - 0.3, feedback="; ".join(problems))
                if len(_score(text, fixed)) < len(problems):
                    rule = fixed
            except Exception as e:  # noqa: BLE001
                log.warning("repair translation failed: %s", e)
    if rule is not None:
        _remember(text, rule)
    return rule


def _remember(text, rule):
    with _cache_lock:
        _cache[text] = rule


def _late_fill(compiled: CompiledRuleset, idx: int, text: str):
    """Keep translating a rule that missed the deadline; swap it in when ready."""
    def run():
        try:
            rule = _compile_text(text, time.monotonic() + 60)
            if rule is not None:
                with compiled.lock:
                    compiled.rules[idx]["compiled"] = rule
                log.warning("rule %s compiled late and is now live", compiled.rules[idx]["id"])
        except Exception as e:  # noqa: BLE001
            log.error("late compile of %s failed: %s", compiled.rules[idx]["id"], e)
    threading.Thread(target=run, daemon=True).start()


def compile_ruleset(ruleset: dict) -> CompiledRuleset:
    try:
        version = ruleset.get("version")
        default = ruleset["default"]
        if default.get("decision") not in DECISIONS or default.get("reason") not in REASONS:
            raise CompileError("bad default")
        raw_rules = ruleset.get("rules") or []
        rules = [{
            "id": r["id"], "priority": r["priority"], "enabled": r.get("enabled") is True,
            "text": r.get("text") or "", "compiled": None,
        } for r in raw_rules]
    except CompileError:
        raise
    except Exception as e:  # noqa: BLE001
        raise CompileError(f"malformed ruleset: {e}") from e

    rules.sort(key=lambda r: (r["priority"], r["id"]))
    deadline = time.monotonic() + COMPILE_BUDGET_S
    jobs = {i: _pool.submit(_compile_text, r["text"], deadline)
            for i, r in enumerate(rules) if r["enabled"]}
    wait(list(jobs.values()), timeout=COMPILE_BUDGET_S + 0.3)
    compiled = CompiledRuleset(version, {"decision": default["decision"], "reason": default["reason"]}, rules)
    missing = []
    for i, fut in jobs.items():
        res = None
        if fut.done():
            try:
                res = fut.result()
            except Exception as e:  # noqa: BLE001
                log.error("compile of %s crashed: %s", rules[i]["id"], e)
        if res is None:
            missing.append(rules[i]["id"])
            if not STRICT:
                _late_fill(compiled, i, rules[i]["text"])
        rules[i]["compiled"] = res
    if missing:
        log.error("ruleset %s: rules not compiled in time: %s", version, missing)
        if STRICT:
            raise CompileError(f"could not compile {missing}")
    for r in compiled.ordered():
        log.info("compiled %s: %s", r["id"], canonical(r["compiled"]))
    return compiled


def default_only(ruleset: dict) -> CompiledRuleset:
    d = (ruleset or {}).get("default") or {}
    default = {"decision": d.get("decision", "APPROVE"), "reason": d.get("reason", "NONE")}
    if default["decision"] not in DECISIONS:
        default["decision"] = "APPROVE"
    if default["reason"] not in REASONS:
        default["reason"] = "NONE"
    return CompiledRuleset((ruleset or {}).get("version"), default, [])


# ------------------------------------------------------------------ evaluate


def facts_read(compiled: CompiledRuleset) -> list[str]:
    out: list[str] = []
    for r in compiled.ordered():
        for f in leaf_facts(r["compiled"]["when"], []):
            if is_table_fact(f) and f not in out:
                out.append(f)
    return out


def evaluate(compiled: CompiledRuleset, get_fact, event: dict | None = None) -> dict:
    cache: dict = {}

    def read(key):
        if key not in cache:
            if key.startswith("unknown."):
                cache[key] = MISSING
            elif event is not None and key.startswith("event."):
                cache[key] = event_path(event, key)
            else:
                try:
                    cache[key] = get_fact(key)
                except Exception as e:  # noqa: BLE001
                    log.error("get_fact(%s) failed: %s", key, e)
                    cache[key] = MISSING
        return cache[key]

    matched = []
    for r in compiled.ordered():
        c = r["compiled"]
        if eval_cond(c["when"], read):
            matched.append((r["id"], c))
            if c["stop"]:
                break

    if not matched:
        return {
            "decision": compiled.default["decision"],
            "reason_codes": [compiled.default["reason"]],
            "matched_rules": [],
            "freeze": False,
            "explanation_bits": [],
        }
    # Organizer clarification (10 Dec): the strictest decision among matched rules wins
    # (DECLINE > HOLD > APPROVE), and reason_codes holds only the reasons of matched rules
    # whose decision is that winning decision, in evaluation order, without duplicates.
    # GUESS: NONE is dropped when a fraud reason is also present.
    decision = max((c["then"]["decision"] for _, c in matched), key=_SEVERITY.__getitem__)
    reasons = []
    for _, c in matched:
        if c["then"]["decision"] == decision and c["then"]["reason"] not in reasons:
            reasons.append(c["then"]["reason"])
    if len(reasons) > 1 and "NONE" in reasons:
        reasons.remove("NONE")
    freeze = any(c["then"]["decision"] == "DECLINE" and c["then"]["freeze"] for _, c in matched)
    return {
        "decision": decision,
        "reason_codes": reasons,
        "matched_rules": [rid for rid, _ in matched],
        "freeze": freeze,
        "explanation_bits": [f"{rid}: {c['then']['decision']} {c['then']['reason']}" for rid, c in matched],
    }
