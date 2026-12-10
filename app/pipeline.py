"""Decision pipeline for one in-order, valid, new event (Problem Statement §8, §10).

process(session, event) -> (status, body). Owned by the service-shell thread.
"""
from datetime import datetime

from starlette.concurrency import run_in_threadpool

from . import rules
from . import features
from .facts_api import MISSING, MONEY_IN, MONEY_OUT


def ack():
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def _ts(ev):
    return datetime.fromisoformat(ev["ts"])


async def _compile(ruleset):
    return await run_in_threadpool(rules.compile_ruleset, ruleset)


async def process(s, ev):
    t = ev["type"]
    try:
        if t == "SESSION_START":
            rs = ev["config"]["rules"]
            try:
                s.compiled = await _compile(rs)
                return 200, ack()
            except rules.CompileError:
                s.compiled = rules.default_only(rs)
                return 422, {"error": "COMPILATION_FAILED"}
        if t == "RULES_UPDATE":
            try:
                s.compiled = await _compile(ev["rules"])
                return 200, ack()
            except rules.CompileError:
                return 422, {"error": "COMPILATION_FAILED"}  # previous ruleset stays live
        if t == "ANALYST_VERDICT":
            _verdict(s, ev)
            return 200, ack()
        if t == "BENEFICIARY_ADD":
            key = (ev["customer"]["id"], ev["beneficiary"]["account_id"])
            s.beneficiary_adds[key] = _ts(ev)
            return 200, ack()
        if t in MONEY_IN:
            s.ledger.credit(ev["account_id"], ev["amount"])
            bal = s.ledger.balance(ev["account_id"])
            return 200, {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [], "actions": [],
                         "balance_after": bal, "facts": {},
                         "explanation": f"Money coming in: credited {ev['amount']} Taka; no rules are run."}
        if t in MONEY_OUT:
            return 200, _money_out(s, ev)
        return 200, ack()
    finally:
        # History = every valid, non-duplicate processed event, whatever its answer (incl. 422).
        s.history.append(ev)
        s.events_by_seq[ev["seq"]] = ev


def _verdict(s, ev):
    ref = ev["ref_seq"]
    stored = s.responses.get(ref)
    if stored and stored[1].get("decision") == "HOLD":
        s.ledger.resolve_verdict(ref, ev["verdict"])
    target = s.events_by_seq.get(ref)
    # §10.4: FRAUD on a TRANSFER marks its payee, whatever we decided about it.
    # GUESS: only for a transfer we actually processed (one never processed/given up is unknown to us).
    if ev["verdict"] == "FRAUD" and target is not None and target["type"] == "TRANSFER":
        s.confirmed_fraud.add(target["counterparty"]["account_id"])


def _money_out(s, ev):
    acct, amt = ev["account_id"], ev["amount"]
    L = s.ledger

    def out(decision, codes, matched, actions, facts, expl):
        return {"decision": decision, "reason_codes": codes, "matched_rules": matched, "actions": actions,
                "balance_after": L.balance(acct), "facts": facts, "explanation": expl}

    # Step 2: frozen
    if L.is_frozen(acct):
        return out("DECLINE", ["ACCOUNT_FROZEN"], [], [], {}, f"Account {acct} is frozen; declined before rules.")
    # Step 3: funds
    if L.balance(acct) < amt:
        return out("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], {},
                   f"Available balance {L.balance(acct)} is lower than the amount {amt}; declined before rules.")

    # Step 4: rules
    cache = {}

    def get_fact(key):
        if key not in cache:
            cache[key] = features.get_fact(s, ev, key)
        return cache[key]

    res = rules.evaluate(s.compiled, get_fact, event=ev)
    decision = res["decision"]
    codes = list(res["reason_codes"])
    matched = list(res["matched_rules"])
    facts = {}
    for k in rules.facts_read(s.compiled):
        v = get_fact(k)
        facts[k] = None if v is MISSING else v

    ts = _ts(ev)
    # Step 5: hold capacity
    if decision == "HOLD" and not L.capacity_left(ts):
        decision, codes = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
    # Step 6: freeze
    actions = []
    if decision == "DECLINE" and res.get("freeze"):
        actions = [{"type": "FREEZE", "account_id": acct}]
        L.freeze(acct)
    # Step 7: apply
    internal_to = None
    if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL":
        internal_to = ev["counterparty"]["account_id"]
    if decision == "APPROVE":
        L.debit(acct, amt, internal_to)
    elif decision == "HOLD":
        L.hold(ev["seq"], acct, amt, internal_to)
        L.use_capacity(ts)

    fact_txt = ", ".join(f"{k}={_fmt(v)}" for k, v in facts.items()) or "none"
    by = ", ".join(matched) if matched else "default"
    expl = f"{decision} by {by} ({', '.join(codes)}); facts: {fact_txt}."
    return out(decision, codes, matched, actions, facts, expl)


def _fmt(v):
    if v is True:
        return "true"
    if v is False:
        return "false"
    if v is None:
        return "null"
    return str(v)
