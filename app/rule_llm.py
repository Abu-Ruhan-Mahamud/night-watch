"""Translate one English rule text into a compiled rule with the Claude API."""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

log = logging.getLogger("nightwatch.rules.llm")

MODEL = os.environ.get("NW_RULES_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("NW_RULES_EFFORT", "low")

_SPEC = (Path(__file__).with_name("rule_spec.txt")).read_text(encoding="utf-8")

SYSTEM = """You compile a bank fraud rule, spoken in English by a risk officer, into the exact JSON rule language below. Your output is executed literally by a decision engine, so it must be exact.

Output ONLY one JSON object, no prose, no code fences:
{"when": <condition>, "then": {"decision": "APPROVE"|"HOLD"|"DECLINE", "reason": <reason>, "freeze": true|false}, "stop": true|false}

condition := {"fact": <keyword>, "op": <operator>, "value": <value>} | {"all": [condition, ...]} | {"any": [condition, ...]} | {"not": condition}
operators: eq, neq, gt, gte, lt, lte, in, not_in, contains_any, is_missing (for is_missing use "value": null)
reasons: ACCOUNT_TAKEOVER, MULE_ACTIVITY, SOCIAL_ENGINEERING_SCAM, CARD_TESTING, DORMANT_REACTIVATION, NONE

How to translate:
- Link every phrase to exactly one keyword of the KEYWORD TABLE below (event fields event.*, built-in facts, features f.*). Read each feature definition carefully: which event types are counted, the key (same account / customer / card / device / payee account), the filter, the window in minutes, and whether "different values", "number of", "sum", "largest", "minutes since" or "latest". Pick the one keyword whose definition matches the words exactly, including the window N. Features with {N} exist only for the listed N.
- If the text mentions something the table does not define (for example a risk score, or a count over a window the table does not list), do NOT substitute a near match. Use a fact named "unknown.<short_snake_case_description_including_any_numbers>", e.g. "unknown.failed_logins_15m". It always reads as missing.
- Boundaries: "X or more"/"at least X" -> gte; "X or less"/"no more than X" -> lte; "more than X" -> gt; "less than X" -> lt; "equals"/"is" -> eq; "is not equal to"/"is something other than" -> neq; "is one of" -> in; "is none of" -> not_in; "contains any of these, ignoring case" -> contains_any; "is missing or null" -> is_missing.
- "it is not the case that ..." -> {"not": ...} over exactly the group it covers.
- "both A and B", "all of these", "three things: ...", "and" -> all. "either A or B", "any one of these" -> any. Respect nesting exactly as spoken. A single condition is a bare leaf (no wrapper needed). An empty list of conditions said to be always true is {"all": []}; never true is {"any": []}.
- "it's a transfer" / "it is a card payment" etc. means event.type eq "TRANSFER" etc., UNLESS the phrase is part of a built-in fact's meaning: "a transfer to a payee they have never paid before" is counterparty.is_new eq true (that fact is only present on transfers, so do not add an event.type leaf for it).
- Values: numbers exactly as written (integers). Quoted text exactly as quoted, keeping case, spacing and Bangla. Published enum values said in plain words map to the exact enum string (e.g. "sent by RTGS" -> event.rail eq "RTGS"; "elderly customers" -> event.customer.segment eq "ELDERLY"; "aged 60 or more" -> event.customer.age_band eq "60+"). true/false are JSON booleans; null is null. If the text names a different type ("the number 1", "the string \\"7000\\""), use that type literally even though it will never match.
- Lists: keep every element, in the order said.
- Outcome: "approve it" -> APPROVE, "hold it" -> HOLD, "decline it" -> DECLINE; reason from "as an account takeover", "as mule activity", "as a social engineering scam", "as card testing", "as a dormant reactivation", "with no fraud reason" -> NONE. freeze is true only if "freeze the account" is said. stop is true for "don't check any further rules", false for "keep checking the rest".
- Add nothing that is not said. Leave out nothing that is said.

Example. Text: "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules."
Output: {"when": {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}, {"fact": "counterparty.is_new", "op": "eq", "value": true}, {"any": [{"fact": "event.amount", "op": "gte", "value": 50000}, {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]}, "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": true}, "stop": true}

Example. Text: "If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep checking the rest."
Output: {"when": {"all": [{"fact": "f.failed_logins_45m", "op": "gte", "value": 2}, {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]}, "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": false}, "stop": false}

THE LANGUAGE SPECIFICATION AND KEYWORD TABLE:
""" + _SPEC

_client = None


def available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def _get_client():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic(max_retries=1)
    return _client


def _extract_json(text: str):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON object in model output")
    obj, _ = json.JSONDecoder().raw_decode(text[start:])
    return obj


def translate(text: str, timeout: float, feedback: str | None = None) -> dict:
    """One model call. Returns the parsed {"when","then","stop"} dict or raises."""
    content = f"Text: {json.dumps(text, ensure_ascii=False)}"
    if feedback:
        content += f"\n\nA previous translation had these problems, fix them: {feedback}"
    client = _get_client()
    resp = client.with_options(timeout=timeout).messages.create(
        model=MODEL,
        max_tokens=4000,
        system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
        output_config={"effort": EFFORT},
        messages=[{"role": "user", "content": content}],
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("model refused")
    out = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    return _extract_json(out)
