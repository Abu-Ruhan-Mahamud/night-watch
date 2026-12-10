"""Keyword table of the Night Watch rule language (Rule Language section 2).

Used to validate compiled rules and to decide which facts are echoed in responses.
"""

EVENT_TYPES = (
    "LOGIN", "DEVICE_CHANGE", "SIM_SWAP", "PASSWORD_RESET", "BENEFICIARY_ADD",
    "TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT",
    "REMITTANCE_IN", "ANALYST_VERDICT",
)

EVENT_FIELDS = (
    "event.type", "event.amount", "event.account_id", "event.customer.id",
    "event.customer.segment", "event.customer.age_band",
    "event.customer.account_age_days", "event.customer.last_active_days",
    "event.customer.avg_monthly_out", "event.customer.home_geo", "event.geo",
    "event.device_id", "event.rail", "event.memo", "event.counterparty.account_id",
    "event.counterparty.bank", "event.counterparty.name",
    "event.counterparty.first_seen", "event.agent_id", "event.card_id",
    "event.merchant.id", "event.merchant.category", "event.merchant.country",
    "event.entry_mode", "event.biller_category", "event.source",
    "event.source_country", "event.success", "event.old_device_id",
    "event.new_device_id", "event.method", "event.beneficiary.account_id",
    "event.beneficiary.bank", "event.beneficiary.name", "event.ref_seq",
    "event.verdict",
)

BUILTIN_FACTS = (
    "account.balance", "txn.hour", "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg", "counterparty.is_new",
    "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
)

_FEATURES_FIXED = (
    "f.agents_90m", "f.bills_20m", "f.card_30m", "f.card_cnt_5m",
    "f.card_count_10m", "f.card_max_120m", "f.card_max_30m", "f.card_txn_15m",
    "f.cash_count_60m", "f.cash_max_45m", "f.cashouts_10m", "f.cp_senders_30m",
    "f.cust_amt_60m", "f.dev_big_60m", "f.dev_fail_30m", "f.dev_people_60m",
    "f.devices_60m", "f.failed_25m", "f.last_memo", "f.last_out_memo",
    "f.last_reset_method", "f.mins_since_device_change", "f.mins_since_fail",
    "f.mins_since_login", "f.mins_since_out", "f.mins_since_reset",
    "f.mins_since_sim_swap", "f.new_device", "f.out_cnt_60m",
    "f.out_new_sum_90m", "f.out_sum_30m_inc", "f.payers_60m", "f.senders_15m",
    "f.senders_to_cp_60m", "f.small_card_10m", "f.tr_max_60m",
)
_FEATURES_WINDOWED = (
    ("f.failed_logins_{N}m", (20, 30, 45, 60)),
    ("f.out_count_{N}m", (10, 15, 20, 25, 30)),
    ("f.out_sum_{N}m", (15, 30, 60, 90)),
)

FEATURES = _FEATURES_FIXED + tuple(
    pat.replace("{N}", str(n)) for pat, ns in _FEATURES_WINDOWED for n in ns
)

# Every non-event keyword a rule can read (built-ins and features).
TABLE_FACTS = frozenset(BUILTIN_FACTS) | frozenset(FEATURES)
KNOWN_EVENT_FIELDS = frozenset(EVENT_FIELDS)

OPERATORS = frozenset({
    "eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing",
})
DECISIONS = frozenset({"APPROVE", "HOLD", "DECLINE"})
REASONS = frozenset({
    "ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING", "DORMANT_REACTIVATION", "NONE",
})

# Prefix the compiler uses for things the text mentions but the table does not
# define (Rule Language 1.6 item 5). They always read as missing and are never echoed.
UNKNOWN_PREFIX = "unknown."


def is_valid_fact_name(name: str) -> bool:
    if not isinstance(name, str) or not name:
        return False
    if name in TABLE_FACTS:
        return True
    if name.startswith("event.") and len(name) > 6:
        return True  # any dotted path of the event is allowed (1.5 item 1)
    if name.startswith(UNKNOWN_PREFIX) and len(name) > len(UNKNOWN_PREFIX):
        return True
    return False


def is_table_fact(name: str) -> bool:
    """A built-in fact or feature: these are echoed in the response's facts."""
    return name in TABLE_FACTS
