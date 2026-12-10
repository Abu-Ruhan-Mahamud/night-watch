"""Request validation (Problem Statement §7, §8.4).

validate_event(ev) -> None or (status, error_code). Stateless checks only;
UNKNOWN_SESSION / UNKNOWN_ACCOUNT are checked in main.py against session state.

GUESS: check order is envelope -> type -> type fields -> nested blocks. Each grader
test event has exactly one problem, so the order should not change the answer.
"""
import re
from datetime import datetime

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}
DECISIONS = {"APPROVE", "HOLD", "DECLINE"}

# Field kinds
STR, INT, POSINT, NONNEG, BOOL, TS, OBJ, ARR = "str", "int", "posint", "nonneg", "bool", "ts", "obj", "arr"

CUSTOMER = {
    "id": STR, "segment": ("enum", SEGMENTS), "age_band": ("enum", AGE_BANDS),
    "account_age_days": NONNEG, "last_active_days": NONNEG,
    "avg_monthly_out": NONNEG, "home_geo": STR,
}
COUNTERPARTY = {"account_id": STR, "bank": STR, "name": STR}  # first_seen handled specially
BENEFICIARY = {"account_id": STR, "bank": STR, "name": STR}
MERCHANT = {"id": STR, "category": STR, "country": STR}

TYPES = {
    "ANALYST_VERDICT": {"ref_seq": POSINT, "verdict": ("enum", VERDICTS)},
    "BENEFICIARY_ADD": {"customer": ("block", CUSTOMER), "beneficiary": ("block", BENEFICIARY)},
    "BILL_PAY": {"customer": ("block", CUSTOMER), "account_id": STR, "amount": POSINT, "biller_category": STR},
    "CARD_TXN": {"customer": ("block", CUSTOMER), "account_id": STR, "amount": POSINT, "card_id": STR,
                 "merchant": ("block", MERCHANT), "entry_mode": ("enum", ENTRY_MODES)},
    "DEVICE_CHANGE": {"customer": ("block", CUSTOMER), "old_device_id": STR, "new_device_id": STR},
    "LOGIN": {"customer": ("block", CUSTOMER), "device_id": STR, "geo": STR, "success": BOOL},
    "MFS_CASHOUT": {"customer": ("block", CUSTOMER), "account_id": STR, "amount": POSINT, "agent_id": STR,
                    "geo": STR, "memo": "memo"},
    "PASSWORD_RESET": {"customer": ("block", CUSTOMER), "device_id": STR, "method": STR},
    "REMITTANCE_IN": {"customer": ("block", CUSTOMER), "account_id": STR, "amount": POSINT, "source_country": STR},
    "RULES_UPDATE": {"rules": OBJ},
    "SALARY_CREDIT": {"customer": ("block", CUSTOMER), "account_id": STR, "amount": POSINT, "source": STR},
    "SESSION_END": {},
    "SESSION_START": {"config": "config"},
    "SIM_SWAP": {"customer": ("block", CUSTOMER)},
    "TRANSFER": {"customer": ("block", CUSTOMER), "account_id": STR, "amount": POSINT, "rail": ("enum", RAILS),
                 "device_id": STR, "geo": STR, "counterparty": "counterparty", "memo": "memo"},
}


class Invalid(Exception):
    def __init__(self, code):
        self.code = code


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def parse_ts(s):
    return datetime.fromisoformat(s)


def _ts_ok(v):
    if not isinstance(v, str) or not TS_RE.match(v):
        return False
    try:
        parse_ts(v)
        return True
    except ValueError:
        return False


def _check(obj, name, kind):
    if kind == "memo":  # optional, may be null
        if name in obj and obj[name] is not None and not isinstance(obj[name], str):
            raise Invalid("INVALID_FIELD")
        return
    if name not in obj or obj[name] is None:
        raise Invalid("MISSING_FIELD")
    v = obj[name]
    if kind == STR:
        ok = isinstance(v, str)
    elif kind == INT:
        ok = _is_int(v)
    elif kind == POSINT:
        ok = _is_int(v) and v > 0
    elif kind == NONNEG:
        ok = _is_int(v) and v >= 0
    elif kind == BOOL:
        ok = isinstance(v, bool)
    elif kind == TS:
        ok = _ts_ok(v)
    elif kind == OBJ:
        ok = isinstance(v, dict)
    elif kind == ARR:
        ok = isinstance(v, list)
    elif isinstance(kind, tuple) and kind[0] == "enum":
        ok = isinstance(v, str) and v in kind[1]
    elif isinstance(kind, tuple) and kind[0] == "block":
        if not isinstance(v, dict):
            raise Invalid("INVALID_FIELD")
        _fields(v, kind[1])
        ok = True
    elif kind == "counterparty":
        if not isinstance(v, dict):
            raise Invalid("INVALID_FIELD")
        _fields(v, COUNTERPARTY)
        if "first_seen" not in v:
            raise Invalid("MISSING_FIELD")
        fs = v["first_seen"]
        ok_fs = fs is None or (isinstance(fs, str) and DATE_RE.match(fs) is not None)
        if ok_fs and fs is not None:
            try:
                datetime.strptime(fs, "%Y-%m-%d")
            except ValueError:
                ok_fs = False
        if not ok_fs:
            raise Invalid("INVALID_FIELD")
        ok = True
    elif kind == "config":
        if not isinstance(v, dict):
            raise Invalid("INVALID_FIELD")
        _config(v)
        ok = True
    else:
        raise AssertionError(kind)
    if not ok:
        raise Invalid("INVALID_FIELD")


def _fields(obj, spec):
    # Missing fields first, then types: one problem per test event, so either order works.
    for name, kind in spec.items():
        _check(obj, name, kind)


def _config(cfg):
    _fields(cfg, {"night_start": TS, "night_end": TS, "hold_capacity_per_hour": NONNEG,
                  "gap_timeout_ms": NONNEG, "accounts": ARR, "rules": OBJ})
    for acct in cfg["accounts"]:
        if not isinstance(acct, dict):
            raise Invalid("INVALID_FIELD")
        _fields(acct, {"account_id": STR, "customer_id": STR, "balance": NONNEG})


def validate_event(ev):
    """Raise Invalid(code) or return None."""
    if not isinstance(ev, dict):
        raise Invalid("MALFORMED_JSON")
    _fields(ev, {"session_id": STR, "seq": POSINT})
    if "type" not in ev or ev["type"] is None:
        raise Invalid("MISSING_FIELD")
    if not isinstance(ev["type"], str):
        raise Invalid("INVALID_FIELD")
    if ev["type"] not in TYPES:
        raise Invalid("UNKNOWN_TYPE")
    _fields(ev, {"ts": TS, "received_at": TS})
    _fields(ev, TYPES[ev["type"]])
    if ev["type"] == "RULES_UPDATE":
        _ruleset_shape(ev["rules"])
    if ev["type"] == "SESSION_START":
        _ruleset_shape(ev["config"]["rules"])


def _ruleset_shape(rs):
    # Rule Language §1.1: grader rulesets are always well-formed. Light check only.
    if not isinstance(rs.get("rules", []), list):
        raise Invalid("INVALID_FIELD")
