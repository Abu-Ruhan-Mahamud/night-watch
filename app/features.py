"""Facts and features for Night Watch (Rule Language §1.5, §1.6, §2).

get_fact(session, event, keyword) -> value or MISSING

`session` is duck-typed. It needs:
  session.history : list of processed, valid, non-duplicate event dicts in seq
                    order, NOT including the current event.
  session.ledger  : object with balance(account_id) -> available balance
                    (only used by account.balance).

Everything else (confirmed fraud payees, beneficiary adds) is derived from the
history, so this module has no other dependency on session/ledger internals.

Lines marked GUESS are interpretations the spec does not pin down exactly.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

try:
    from .facts_api import MISSING  # shared sentinel owned by the service shell
except Exception:  # pragma: no cover - lets the module run standalone in tests
    class _Missing:
        _inst = None

        def __new__(cls):
            if cls._inst is None:
                cls._inst = super().__new__(cls)
            return cls._inst

        def __repr__(self):
            return "MISSING"

        def __bool__(self):
            return False

    MISSING = _Missing()

DHAKA = timezone(timedelta(hours=6))

OUT_TYPES = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")
IN_TYPES = ("SALARY_CREDIT", "REMITTANCE_IN")
GEO_OUT_TYPES = ("TRANSFER", "MFS_CASHOUT")  # money-out events that carry a geo


# ---------------------------------------------------------------- helpers

_ts_cache: dict = {}


def parse_ts(s):
    """Parse 'YYYY-MM-DDTHH:MM:SS+06:00' to an aware datetime (cached)."""
    d = _ts_cache.get(s)
    if d is None:
        d = datetime.fromisoformat(s)
        if d.tzinfo is None:  # never expected; treat as Dhaka time
            d = d.replace(tzinfo=DHAKA)
        _ts_cache[s] = d
    return d


def epoch(ev) -> int:
    return int(parse_ts(ev["ts"]).timestamp())


def _get_path(obj, path):
    """Dotted-path lookup; MISSING if absent or null."""
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return MISSING if cur is None else cur


def _tkey(v):
    """Strict-typed identity so that 1, 1.0 and True never compare equal."""
    return (type(v).__name__, v)


# Key extractors: the value shared between the current and the past event.
KEYS = {
    "account": lambda e: _get_path(e, "account_id"),
    "customer": lambda e: _get_path(e, "customer.id"),
    "card": lambda e: _get_path(e, "card_id"),
    "device": lambda e: _get_path(e, "device_id"),
    "payee": lambda e: _get_path(e, "counterparty.account_id"),
}


def _amount(e):
    a = e.get("amount")
    # bool is an int subclass; never treat it as an amount
    if isinstance(a, bool) or not isinstance(a, int):
        return MISSING
    return a


# ---------------------------------------------------------------- feature table
# kind: count | distinct | sum | max | last | mins_since
# types: event types counted; key: shared key; window: minutes or None;
# inc: current event also counts if it qualifies; filt: extra predicate;
# field: value used by distinct/sum/max/last.

def _fail(e):
    return e.get("success") is False


def _ok(e):
    return e.get("success") is True


def _big(e):
    a = _amount(e)
    return a is not MISSING and a >= 10000


def _small(e):
    a = _amount(e)
    return a is not MISSING and a <= 100


def _first_seen_missing(e):
    return _get_path(e, "counterparty.first_seen") is MISSING


FEATURES: dict[str, dict] = {
    "f.agents_90m": dict(kind="distinct", types=("MFS_CASHOUT",), key="account", window=90, inc=True, field="agent_id"),
    "f.bills_20m": dict(kind="count", types=("BILL_PAY",), key="account", window=20),
    "f.card_30m": dict(kind="count", types=("CARD_TXN",), key="card", window=30),
    "f.card_cnt_5m": dict(kind="count", types=("CARD_TXN",), key="card", window=5),
    "f.card_count_10m": dict(kind="count", types=("CARD_TXN",), key="card", window=10),
    "f.card_max_120m": dict(kind="max", types=("CARD_TXN",), key="card", window=120, inc=True),
    "f.card_max_30m": dict(kind="max", types=("CARD_TXN",), key="card", window=30),
    "f.card_txn_15m": dict(kind="count", types=("CARD_TXN",), key="card", window=15),
    "f.cash_count_60m": dict(kind="count", types=("MFS_CASHOUT",), key="customer", window=60),
    "f.cash_max_45m": dict(kind="max", types=("MFS_CASHOUT",), key="account", window=45),
    "f.cashouts_10m": dict(kind="count", types=("MFS_CASHOUT",), key="account", window=10),
    "f.cp_senders_30m": dict(kind="distinct", types=("TRANSFER",), key="payee", window=30, inc=True, field="account_id"),
    "f.cust_amt_60m": dict(kind="sum", types=("TRANSFER", "LOGIN"), key="customer", window=60),
    "f.dev_big_60m": dict(kind="count", types=("TRANSFER", "MFS_CASHOUT"), key="device", window=60, filt=_big),
    "f.dev_fail_30m": dict(kind="count", types=("LOGIN",), key="device", window=30, filt=_fail),
    "f.dev_people_60m": dict(kind="distinct", types=("LOGIN", "TRANSFER"), key="device", window=60, field="customer.id"),
    "f.devices_60m": dict(kind="distinct", types=("LOGIN",), key="customer", window=60, field="device_id"),
    "f.failed_25m": dict(kind="count", types=("LOGIN",), key="customer", window=25, filt=_fail),
    "f.last_memo": dict(kind="last", types=("TRANSFER",), key="account", field="memo"),
    "f.last_out_memo": dict(kind="last", types=("TRANSFER", "MFS_CASHOUT"), key="account", field="memo"),
    "f.last_reset_method": dict(kind="last", types=("PASSWORD_RESET",), key="customer", field="method"),
    "f.mins_since_device_change": dict(kind="mins_since", types=("DEVICE_CHANGE",), key="customer"),
    "f.mins_since_fail": dict(kind="mins_since", types=("LOGIN",), key="customer", filt=_fail),
    "f.mins_since_login": dict(kind="mins_since", types=("LOGIN",), key="customer", filt=_ok),
    "f.mins_since_out": dict(kind="mins_since", types=OUT_TYPES, key="account"),
    "f.mins_since_reset": dict(kind="mins_since", types=("PASSWORD_RESET",), key="customer"),
    "f.mins_since_sim_swap": dict(kind="mins_since", types=("SIM_SWAP",), key="customer"),
    "f.new_device": dict(kind="last", types=("DEVICE_CHANGE",), key="customer", field="new_device_id"),
    "f.out_cnt_60m": dict(kind="count", types=OUT_TYPES, key="account", window=60),
    "f.out_new_sum_90m": dict(kind="sum", types=("TRANSFER",), key="account", window=90, filt=_first_seen_missing),
    "f.out_sum_30m_inc": dict(kind="sum", types=OUT_TYPES, key="account", window=30, inc=True),
    "f.payers_60m": dict(kind="distinct", types=("TRANSFER",), key="payee", window=60, field="account_id"),
    "f.senders_15m": dict(kind="distinct", types=("TRANSFER",), key="payee", window=15, inc=True, field="account_id"),
    "f.senders_to_cp_60m": dict(kind="distinct", types=("TRANSFER",), key="payee", window=60, inc=True, field="account_id"),
    "f.small_card_10m": dict(kind="count", types=("CARD_TXN",), key="card", window=10, filt=_small),
    "f.tr_max_60m": dict(kind="max", types=("TRANSFER",), key="account", window=60),
}
for _n in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{_n}m"] = dict(kind="count", types=("LOGIN",), key="customer", window=_n, filt=_fail)
for _n in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{_n}m"] = dict(kind="count", types=OUT_TYPES, key="account", window=_n)
for _n in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{_n}m"] = dict(kind="sum", types=OUT_TYPES, key="account", window=_n)


def compute_feature(history, event, spec):
    key_fn = KEYS[spec["key"]]
    cur_key = key_fn(event)
    if cur_key is MISSING:
        return MISSING  # §1.6 item 3: no value at the key -> feature missing
    ck = _tkey(cur_key)
    types = spec["types"]
    filt = spec.get("filt")
    kind = spec["kind"]
    t = epoch(event)
    window = spec.get("window")
    lo = t - window * 60 if window is not None else None

    def qualifies(e):
        if e.get("type") not in types:
            return False
        k = key_fn(e)
        if k is MISSING or _tkey(k) != ck:
            return False
        if lo is not None:
            te = epoch(e)
            if te < lo or te > t:
                return False
        return filt is None or filt(e)

    if kind in ("last", "mins_since"):
        for e in reversed(history):  # history is in seq (= ts) order
            if qualifies(e):
                if kind == "mins_since":
                    return (t - epoch(e)) // 60
                v = _get_path(e, spec["field"])
                return v  # MISSING when that event has no such field / null
        return MISSING

    pool = [e for e in history if qualifies(e)]
    if spec.get("inc") and qualifies(event):
        pool.append(event)

    if kind == "count":
        return len(pool)
    if kind == "sum":
        total = 0
        for e in pool:
            a = _amount(e)
            if a is not MISSING:
                total += a
        return total
    if kind == "max":
        amts = [a for a in (_amount(e) for e in pool) if a is not MISSING]
        return max(amts) if amts else MISSING
    if kind == "distinct":
        vals = set()
        for e in pool:
            v = _get_path(e, spec["field"])
            if v is not MISSING:  # GUESS: past events without the value are skipped
                vals.add(_tkey(v))
        return len(vals)
    raise ValueError(kind)


# ---------------------------------------------------------------- built-ins

def _confirmed_fraud_payees(history):
    """Payees named by a FRAUD verdict on an earlier, already processed TRANSFER."""
    seen = {}
    out = set()
    for e in history:
        seen[e.get("seq")] = e
        if e.get("type") == "ANALYST_VERDICT" and e.get("verdict") == "FRAUD":
            ref = seen.get(e.get("ref_seq"))  # must have been processed before the verdict
            if ref is not None and ref.get("type") == "TRANSFER" and ref is not e:
                p = _get_path(ref, "counterparty.account_id")
                if p is not MISSING:
                    out.add(_tkey(p))
    return out


def _builtin(session, event, kw):
    et = event.get("type")
    is_out = et in OUT_TYPES
    if kw == "account.balance":
        if not is_out:
            return MISSING
        return session.ledger.balance(event["account_id"])
    if kw == "txn.hour":
        if not is_out:
            return MISSING
        return parse_ts(event["ts"]).astimezone(DHAKA).hour
    if kw == "txn.geo_is_home":
        if et not in GEO_OUT_TYPES:
            return MISSING
        geo = _get_path(event, "geo")
        home = _get_path(event, "customer.home_geo")
        if geo is MISSING or home is MISSING:  # GUESS: null geo -> missing
            return MISSING
        return geo == home
    if kw == "txn.amount_pct_of_monthly_avg":
        if not is_out:
            return MISSING
        amt = _amount(event)
        avg = _get_path(event, "customer.avg_monthly_out")
        if amt is MISSING or isinstance(avg, bool) or not isinstance(avg, int):
            return MISSING
        return (amt * 100) // max(1, avg)
    if et != "TRANSFER":
        return MISSING if kw.startswith("counterparty.") else None
    cp = event.get("counterparty") or {}
    if kw == "counterparty.is_new":
        return cp.get("first_seen") is None
    if kw == "counterparty.first_seen_days":
        fs = cp.get("first_seen")
        if fs is None:
            return MISSING
        try:
            d0 = datetime.strptime(fs, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return MISSING
        today = parse_ts(event["ts"]).astimezone(DHAKA).date()
        return (today - d0).days
    if kw == "counterparty.confirmed_fraud":
        p = cp.get("account_id")
        if p is None:
            return MISSING
        return _tkey(p) in _confirmed_fraud_payees(session.history)
    if kw == "counterparty.mins_since_beneficiary_add":
        p = cp.get("account_id")
        cust = _get_path(event, "customer.id")
        if p is None or cust is MISSING:
            return MISSING
        t = epoch(event)
        for e in reversed(session.history):
            if (e.get("type") == "BENEFICIARY_ADD"
                    and _get_path(e, "customer.id") == cust
                    and _tkey(_get_path(e, "beneficiary.account_id")) == _tkey(p)):
                return (t - epoch(e)) // 60
        return MISSING
    return None  # not a built-in


BUILTINS = {
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days",
    "counterparty.confirmed_fraud", "counterparty.mins_since_beneficiary_add",
}


def is_known_keyword(kw: str) -> bool:
    return kw in BUILTINS or kw in FEATURES or kw.startswith("event.")


def get_fact(session, event, keyword):
    """Value of a keyword for this event, or MISSING (§1.5)."""
    if keyword.startswith("event."):
        return _get_path(event, keyword[len("event."):])
    if keyword in FEATURES:
        return compute_feature(session.history, event, FEATURES[keyword])
    if keyword in BUILTINS:
        return _builtin(session, event, keyword)
    return MISSING  # §1.6 item 5: anything not in the table is missing


def facts_output(session, event, keywords):
    """The response's `facts` object for the given keywords (non-event.* ones).

    Values are JSON-ready: MISSING -> None. Unknown names are echoed as null.
    """
    out = {}
    for kw in keywords:
        if kw.startswith("event."):
            continue  # §8.2: do not echo event.* fields
        v = get_fact(session, event, kw)
        out[kw] = None if v is MISSING else v
    return out
