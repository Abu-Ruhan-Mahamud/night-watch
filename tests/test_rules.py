"""Tests for the rule compiler and engine. Run: python -m pytest tests/test_rules.py -q"""
import json
import time
from pathlib import Path

import pytest

from app import rule_llm, rules
from app.facts_api import MISSING
from app.rule_eval import eval_leaf
from app.rule_parser import check_numbers, extract_outcome, fallback_parse

NIGHT0 = Path("/mnt/project-files/BYTECITY_AIHackathon_RUET_CSEFEST_2K27/problem_set/Night_Watch_Night_0.json")

R2_EXPECTED = [
    {"id": "R-ATO-02",
     "when": {"all": [
         {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
         {"fact": "counterparty.is_new", "op": "eq", "value": True},
         {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
                  {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]},
     "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
     "stop": True},
    {"id": "R-ATO-03",
     "when": {"all": [
         {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
         {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]},
     "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
     "stop": False},
]


def night0():
    d = json.loads(NIGHT0.read_text())
    r1 = d["deliveries"][0]["event"]["config"]["rules"]
    r2 = d["deliveries"][4]["event"]["rules"]
    return d, r1, r2


@pytest.fixture(autouse=True)
def no_api(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    rules._cache.clear()


# ------------------------------------------------------------- operators

@pytest.mark.parametrize("op,fact,value,want", [
    ("eq", True, True, True), ("eq", True, 1, False), ("eq", 1, True, False),
    ("eq", "Cash", "cash", False), ("eq", MISSING, None, False), ("eq", None, None, False),
    ("neq", "A", "B", True), ("neq", MISSING, "B", False), ("neq", 5, "5", False),
    ("gt", 5, 4, True), ("gte", 4, 4, True), ("lt", True, 4, False), ("lte", "3", 4, False),
    ("gte", 2**40, 2**40, True),
    ("in", "BD", ["BD", "IN"], True), ("in", 1, [True], False), ("in", "x", [], False),
    ("not_in", "x", [], True), ("not_in", MISSING, ["x"], False), ("not_in", 1, ["1"], True),
    ("contains_any", "Invest BONUS", ["bonus"], True), ("contains_any", "abc", [], False),
    ("contains_any", "abc", [""], True), ("contains_any", 5, ["5"], False),
    ("contains_any", "Café", ["café"], True),
    ("is_missing", MISSING, None, True), ("is_missing", None, None, True), ("is_missing", "", None, False),
])
def test_leaf(op, fact, value, want):
    assert eval_leaf(op, fact, value) is want


# ------------------------------------------------------------- deterministic parts

def test_outcome_words():
    _, r1, r2 = night0()
    assert extract_outcome(r2["rules"][0]["text"]) == {
        "decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True, "stop": True}
    assert extract_outcome(r2["rules"][1]["text"]) == {
        "decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False, "stop": False}


def test_fallback_parses_night0_exactly():
    _, r1, r2 = night0()
    assert fallback_parse(r1["rules"][0]["text"]) == {k: v for k, v in R2_EXPECTED[0].items() if k != "id"}
    for rule, want in zip(r2["rules"], R2_EXPECTED):
        assert fallback_parse(rule["text"]) == {k: v for k, v in want.items() if k != "id"}


def test_number_check_catches_wrong_threshold():
    _, _, r2 = night0()
    bad = json.loads(json.dumps(R2_EXPECTED[1]))
    bad["when"]["all"][0]["value"] = 3
    assert check_numbers(r2["rules"][1]["text"], bad)
    assert not check_numbers(r2["rules"][1]["text"], R2_EXPECTED[1])


# ------------------------------------------------------------- compile + evaluate

def test_compile_without_api_uses_parser():
    _, _, r2 = night0()
    c = rules.compile_ruleset(r2)
    assert c.as_json() == R2_EXPECTED
    assert rules.facts_read(c) == [
        "f.mins_since_sim_swap", "counterparty.is_new", "f.out_count_10m", "f.failed_logins_45m"]


def test_night0_seq6_decision():
    d, _, r2 = night0()
    c = rules.compile_ruleset(r2)
    ev = d["deliveries"][5]["event"]
    want = d["deliveries"][5]["body"]
    feats = dict(want["facts"])
    res = rules.evaluate(c, lambda k: feats.get(k, MISSING), event=ev)
    assert res["decision"] == want["decision"] == "HOLD"
    assert res["reason_codes"] == want["reason_codes"]
    assert res["matched_rules"] == want["matched_rules"]
    assert res["freeze"] is False


def test_no_match_uses_default():
    _, _, r2 = night0()
    c = rules.compile_ruleset(r2)
    res = rules.evaluate(c, lambda k: MISSING, event={"type": "TRANSFER", "amount": 10})
    assert res == {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [],
                   "freeze": False, "explanation_bits": []}


def test_stop_rule_and_priority_ties():
    rs = {"version": "x", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
        {"id": "B", "priority": 5, "enabled": True, "text": "t2"},
        {"id": "A", "priority": 5, "enabled": True, "text": "t1"},
        {"id": "C", "priority": 1, "enabled": False, "text": "t3"},
    ]}
    always = {"all": []}
    rules._cache["t1"] = {"when": always, "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False}, "stop": True}
    rules._cache["t2"] = {"when": always, "then": {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": True}, "stop": False}
    c = rules.compile_ruleset(rs)
    res = rules.evaluate(c, lambda k: MISSING)
    assert res["matched_rules"] == ["A"] and res["decision"] == "HOLD"


def test_combination_of_non_stop_rules():
    rs = {"version": "x", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
        {"id": "A", "priority": 1, "enabled": True, "text": "t1"},
        {"id": "B", "priority": 2, "enabled": True, "text": "t2"},
    ]}
    always = {"all": []}
    rules._cache["t1"] = {"when": always, "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False}, "stop": False}
    rules._cache["t2"] = {"when": always, "then": {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": True}, "stop": False}
    res = rules.evaluate(rules.compile_ruleset(rs), lambda k: MISSING)
    assert res["decision"] == "DECLINE"
    assert res["reason_codes"] == ["CARD_TESTING"]  # only the winning decision's rules
    assert res["matched_rules"] == ["A", "B"] and res["freeze"] is True


def test_unknown_fact_reads_missing_and_is_not_echoed():
    rs = {"version": "x", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
        {"id": "A", "priority": 1, "enabled": True, "text": "t"}]}
    rules._cache["t"] = {"when": {"not": {"fact": "unknown.risk_score", "op": "gte", "value": 80}},
                         "then": {"decision": "HOLD", "reason": "NONE", "freeze": False}, "stop": True}
    c = rules.compile_ruleset(rs)
    assert rules.facts_read(c) == []
    assert rules.evaluate(c, lambda k: 99)["decision"] == "HOLD"


def test_default_only():
    c = rules.default_only({"default": {"decision": "HOLD", "reason": "NONE"}})
    assert rules.evaluate(c, lambda k: MISSING)["decision"] == "HOLD"


def test_malformed_ruleset_raises():
    with pytest.raises(rules.CompileError):
        rules.compile_ruleset({"rules": []})


# ------------------------------------------------------------- model path (mocked)

def _api_on(monkeypatch, fn):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(rule_llm, "translate", fn)


def test_model_answer_used_and_outcome_corrected(monkeypatch):
    _, _, r2 = night0()

    def fake(text, timeout, feedback=None):
        want = R2_EXPECTED[0] if "Once that matches" in text else R2_EXPECTED[1]
        out = json.loads(json.dumps({k: v for k, v in want.items() if k != "id"}))
        out["stop"] = not out["stop"]  # model gets stop wrong; the outcome words fix it
        return out
    _api_on(monkeypatch, fake)
    assert rules.compile_ruleset(r2).as_json() == R2_EXPECTED


def test_wrong_model_threshold_loses_to_parser(monkeypatch):
    _, _, r2 = night0()

    def fake(text, timeout, feedback=None):
        want = R2_EXPECTED[0] if "Once that matches" in text else R2_EXPECTED[1]
        out = json.loads(json.dumps({k: v for k, v in want.items() if k != "id"}))
        if "45 minutes" in text:
            out["when"]["all"][0]["fact"] = "f.failed_logins_30m"
        return out
    _api_on(monkeypatch, fake)
    assert rules.compile_ruleset(r2).as_json() == R2_EXPECTED


def test_slow_model_rule_filled_in_later(monkeypatch):
    monkeypatch.setattr(rules, "COMPILE_BUDGET_S", 0.5)
    text = "Some wording the pattern parser cannot read, so hold it as mule activity and keep checking the rest."

    def fake(t, timeout, feedback=None):
        time.sleep(1.0)
        return {"when": {"fact": "event.amount", "op": "gte", "value": 1},
                "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False}, "stop": False}
    _api_on(monkeypatch, fake)
    rs = {"version": "x", "default": {"decision": "APPROVE", "reason": "NONE"},
          "rules": [{"id": "A", "priority": 1, "enabled": True, "text": text}]}
    c = rules.compile_ruleset(rs)  # no 422: the rule is left out for now
    assert c.ordered() == []
    time.sleep(3.5)
    assert [r["id"] for r in c.ordered()] == ["A"]


@pytest.mark.parametrize("text,when", [
    ('If the memo contains any of these, ignoring case: "invest", "bonus", and it\'s a transfer to a payee they have never paid before, hold it for the analysts as a social engineering scam, and keep checking the rest.',
     {"all": [{"fact": "event.memo", "op": "contains_any", "value": ["invest", "bonus"]},
              {"fact": "counterparty.is_new", "op": "eq", "value": True}]}),
    ("Decline it as card testing when the same card has made 3 or more card payments in the 5 minutes before this one. Once that matches, don't check any further rules.",
     {"fact": "f.card_cnt_5m", "op": "gte", "value": 3}),
    ('If it is not the case that the merchant\'s country is one of "BD", then hold it with no fraud reason and keep checking the rest.',
     {"not": {"fact": "event.merchant.country", "op": "in", "value": ["BD"]}}),
    ("If the transfer is sent by RTGS and the amount is more than 100000 Taka, approve it with no fraud reason and don't check any further rules.",
     {"all": [{"fact": "event.rail", "op": "eq", "value": "RTGS"},
              {"fact": "event.amount", "op": "gt", "value": 100000}]}),
])
def test_fallback_other_phrasings(text, when):
    assert fallback_parse(text)["when"] == when


def test_fallback_undefined_concept_reads_missing():
    # "risk score" is not in the table: it becomes an unknown.* fact that reads as missing
    got = fallback_parse("If either the customer's risk score is at least 80 or the amount is 5 or more, "
                          "decline it as an account takeover and keep checking the rest.")
    assert got["when"]["any"][0]["fact"].startswith("unknown.")
    assert got["when"]["any"][1] == {"fact": "event.amount", "op": "gte", "value": 5}


def test_reason_codes_from_winning_decision_only():
    rs = {"version": "x", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
        {"id": "A", "priority": 1, "enabled": True, "text": "u1"},
        {"id": "B", "priority": 2, "enabled": True, "text": "u2"},
        {"id": "C", "priority": 3, "enabled": True, "text": "u3"},
        {"id": "D", "priority": 4, "enabled": True, "text": "u4"},
    ]}
    always = {"all": []}
    rules._cache["u1"] = {"when": always, "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False}
    rules._cache["u2"] = {"when": always, "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False}, "stop": False}
    rules._cache["u3"] = {"when": always, "then": {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False}, "stop": False}
    rules._cache["u4"] = {"when": always, "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False}
    res = rules.evaluate(rules.compile_ruleset(rs), lambda k: MISSING)
    assert res["decision"] == "HOLD"
    assert res["reason_codes"] == ["ACCOUNT_TAKEOVER", "MULE_ACTIVITY"]
    assert res["matched_rules"] == ["A", "B", "C", "D"]
    assert res["freeze"] is False
