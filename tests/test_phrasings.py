"""Varied rule phrasings the pattern parser must compile exactly (Rule Language 1.7)."""
import pytest

from app.rule_parser import fallback_parse


def L(f, op, v):
    return {"fact": f, "op": op, "value": v}


CASES = [
    # --- outcome placement ---------------------------------------------------
    ("When the amount is 50000 Taka or more, hold it for the analysts as mule activity, and keep checking the rest.",
     L("event.amount", "gte", 50000), ("HOLD", "MULE_ACTIVITY", False, False)),
    ("Hold it as mule activity if the amount is more than 20000 Taka, and keep checking the rest.",
     L("event.amount", "gt", 20000), ("HOLD", "MULE_ACTIVITY", False, False)),
    ("Approve it with no fraud reason whenever the amount is less than 100 Taka. Don't check any further rules.",
     L("event.amount", "lt", 100), ("APPROVE", "NONE", False, True)),
    ("Decline it as card testing and freeze the account if the same card made 5 or more card payments in the 10 minutes before this one; don't check any further rules.",
     L("f.card_count_10m", "gte", 5), ("DECLINE", "CARD_TESTING", True, True)),
    # --- features --------------------------------------------------------------
    ("If the account has sent a total of 100000 Taka or more in outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 60 minutes before this one, hold it as mule activity and keep checking the rest.",
     L("f.out_sum_60m", "gte", 100000), None),
    ("If the sum of the amounts of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from this account in the 30 minutes before this event, counting this one too, is more than 80000, hold it as mule activity and keep checking the rest.",
     L("f.out_sum_30m_inc", "gt", 80000), None),
    ("If the account made 3 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 60 minutes before this one, hold it as mule activity and keep checking the rest.",
     L("f.out_cnt_60m", "gte", 3), None),
    ("If the customer failed to log in at least 3 times in the 25 minutes before this event, decline it as an account takeover and keep checking the rest.",
     L("f.failed_25m", "gte", 3), None),
    ("If the same device had 2 or more failed logins in the 30 minutes before this event, hold it as an account takeover and keep checking the rest.",
     L("f.dev_fail_30m", "gte", 2), None),
    ("If the customer logged in from 3 or more different devices in the 60 minutes before this event, hold it as an account takeover and keep checking the rest.",
     L("f.devices_60m", "gte", 3), None),
    ("If this account's MFS cash-outs in the 90 minutes before this event, this one included, went through 3 or more different agents, decline it as mule activity and keep checking the rest.",
     L("f.agents_90m", "gte", 3), None),
    ("If 4 or more different accounts sent transfers to this payee account in the 15 minutes before this one, counting this one, hold it as mule activity and keep checking the rest.",
     L("f.senders_15m", "gte", 4), None),
    ("If 5 or more different accounts sent transfers to this payee account in the 60 minutes before this one, not counting this one, hold it as mule activity and keep checking the rest.",
     L("f.payers_60m", "gte", 5), None),
    ("If the same device was used by 2 or more different customers for logins or transfers in the 60 minutes before this event, hold it as an account takeover and keep checking the rest.",
     L("f.dev_people_60m", "gte", 2), None),
    ("If the largest card payment on this card in the 30 minutes before this one is less than 200 Taka, hold it as card testing and keep checking the rest.",
     L("f.card_max_30m", "lt", 200), None),
    ("If the card made 3 or more card payments of 100 Taka or less in the 10 minutes before this one, decline it as card testing and keep checking the rest.",
     L("f.small_card_10m", "gte", 3), None),
    ("If the device made 2 or more transfers or MFS cash-outs of at least 10000 Taka in the 60 minutes before this one, hold it as mule activity and keep checking the rest.",
     L("f.dev_big_60m", "gte", 2), None),
    ("If the customer made 2 or more MFS cash-outs in the 60 minutes before this one, hold it as mule activity and keep checking the rest.",
     L("f.cash_count_60m", "gte", 2), None),
    ("If the account made 2 or more bill payments in the 20 minutes before this one, hold it with no fraud reason and keep checking the rest.",
     L("f.bills_20m", "gte", 2), None),
    ("If the account sent 30000 Taka or more in transfers to payees it had never paid before in the 90 minutes before this one, hold it as a social engineering scam and keep checking the rest.",
     L("f.out_new_sum_90m", "gte", 30000), None),
    ("If the largest transfer from this account in the 60 minutes before this one is at least 40000 Taka, hold it as mule activity and keep checking the rest.",
     L("f.tr_max_60m", "gte", 40000), None),
    ("If the customer's last successful login was 5 minutes ago or less, approve it with no fraud reason and keep checking the rest.",
     L("f.mins_since_login", "lte", 5), None),
    ("If the customer's last failed login was less than 10 minutes ago, hold it as an account takeover and keep checking the rest.",
     L("f.mins_since_fail", "lt", 10), None),
    ("If the customer's password was reset 30 minutes ago or less, hold it as an account takeover and keep checking the rest.",
     L("f.mins_since_reset", "lte", 30), None),
    ("If the customer changed devices no more than 120 minutes ago, hold it as an account takeover and keep checking the rest.",
     L("f.mins_since_device_change", "lte", 120), None),
    ("If the account's last outgoing payment (a transfer, MFS cash-out, card payment or bill payment) was 2 minutes ago or less, hold it as mule activity and keep checking the rest.",
     L("f.mins_since_out", "lte", 2), None),
    ("If the customer added this payee as a beneficiary 15 minutes ago or less, hold it as a social engineering scam and keep checking the rest.",
     L("counterparty.mins_since_beneficiary_add", "lte", 15), None),
    ("If the method of the customer's latest password reset is \"CALL_CENTER\", hold it as an account takeover and keep checking the rest.",
     L("f.last_reset_method", "eq", "CALL_CENTER"), None),
    ("If the memo of the account's latest transfer contains any of these, ignoring case: \"loan\", \"ঋণ\", hold it as a social engineering scam and keep checking the rest.",
     L("f.last_memo", "contains_any", ["loan", "ঋণ"]), None),
    # --- built-ins and event fields ---------------------------------------------
    ("If the payee has been confirmed as a fraudster by the analysts, decline it as mule activity and don't check any further rules.",
     L("counterparty.confirmed_fraud", "eq", True), None),
    ("If the amount is 300 percent or more of the customer's average monthly outgoing amount, hold it as an account takeover and keep checking the rest.",
     L("txn.amount_pct_of_monthly_avg", "gte", 300), None),
    ("If the hour in Dhaka is less than 5, hold it with no fraud reason and keep checking the rest.",
     L("txn.hour", "lt", 5), None),
    ("If the available balance is less than 1000 Taka, approve it with no fraud reason and keep checking the rest.",
     L("account.balance", "lt", 1000), None),
    ("If the customer first paid this payee 2 days ago or less, hold it as a social engineering scam and keep checking the rest.",
     L("counterparty.first_seen_days", "lte", 2), None),
    ("If the customer was last active 180 days ago or more, hold it as a dormant reactivation and keep checking the rest.",
     L("event.customer.last_active_days", "gte", 180), None),
    ("If the customer's account was opened 30 days ago or less, hold it as mule activity and keep checking the rest.",
     L("event.customer.account_age_days", "lte", 30), None),
    ("If the event was made in the customer's home city, approve it with no fraud reason and keep checking the rest.",
     L("txn.geo_is_home", "eq", True), None),
    ("If the merchant's category is one of \"GAMING\", \"CRYPTO\", hold it as card testing and keep checking the rest.",
     L("event.merchant.category", "in", ["GAMING", "CRYPTO"]), None),
    ("If the card was used online, hold it as card testing and keep checking the rest.",
     L("event.entry_mode", "eq", "ONLINE"), None),
    ("If the memo is missing or null, approve it with no fraud reason and keep checking the rest.",
     L("event.memo", "is_missing", None), None),
    ("If the payee's bank is not equal to \"Eastern Bank\", hold it with no fraud reason and keep checking the rest.",
     L("event.counterparty.bank", "neq", "Eastern Bank"), None),
    ("If the customer is aged 60 or more, hold it as a social engineering scam and keep checking the rest.",
     L("event.customer.age_band", "eq", "60+"), None),
    ("If the customer is an elderly customer, hold it as a social engineering scam and keep checking the rest.",
     L("event.customer.segment", "eq", "ELDERLY"), None),
    ("If the rail is none of these: \"RTGS\", hold it with no fraud reason and keep checking the rest.",
     L("event.rail", "not_in", ["RTGS"]), None),
    # --- types ---------------------------------------------------------------------
    ("If whether the payee is new equals the number 1, decline it as mule activity and keep checking the rest.",
     L("counterparty.is_new", "eq", 1), None),
    ("If the amount equals the string \"7000\", decline it as mule activity and keep checking the rest.",
     L("event.amount", "eq", "7000"), None),
    ("If the merchant's country is one of an empty list of values, which is never true, hold it with no fraud reason and keep checking the rest.",
     L("event.merchant.country", "in", []), None),
    ("If all of an empty list of conditions are met, which is always true, approve it with no fraud reason and keep checking the rest.",
     {"all": []}, None),
    # --- grouping ----------------------------------------------------------------------
    ("If both the amount is at least 10000 and the payee is one they have never paid before, hold it as a social engineering scam and keep checking the rest.",
     {"all": [L("event.amount", "gte", 10000), L("counterparty.is_new", "eq", True)]}, None),
    ("If either the amount is at least 10000 or both the memo contains any of these, ignoring case: \"gift\" and the payee is new, hold it as a social engineering scam and keep checking the rest.",
     {"any": [L("event.amount", "gte", 10000),
              {"all": [L("event.memo", "contains_any", ["gift"]), L("counterparty.is_new", "eq", True)]}]}, None),
    ("If any one of these is true: the amount is more than 90000, the hour is less than 4, or the payee has been confirmed as a fraudster, hold it as mule activity and keep checking the rest.",
     {"any": [L("event.amount", "gt", 90000), L("txn.hour", "lt", 4), L("counterparty.confirmed_fraud", "eq", True)]}, None),
    ("If all of these hold: the amount is more than 5000, the card was used online, and it is not the case that the merchant's country is one of \"BD\", decline it as card testing and keep checking the rest.",
     {"all": [L("event.amount", "gt", 5000), L("event.entry_mode", "eq", "ONLINE"),
              {"not": L("event.merchant.country", "in", ["BD"])}]}, None),
    ("If it is not the case that both the amount is less than 1000 and the payee is new, approve it with no fraud reason and keep checking the rest.",
     {"not": {"all": [L("event.amount", "lt", 1000), L("counterparty.is_new", "eq", True)]}}, None),
    ("If the customer's risk score is at least 80, decline it as an account takeover and keep checking the rest.",
     L("unknown.customer_s_risk_score", "gte", 80), None),
    ("If the customer failed to log in 3 or more times in the 15 minutes before this event, decline it as an account takeover and keep checking the rest.",
     L("unknown.failed_logins_15m", "gte", 3), None),
    ("If the amount is -5 or less, approve it with no fraud reason and keep checking the rest.",
     L("event.amount", "lte", -5), None),
    ("Decline it as mule activity, freeze the account and don't check any further rules when both of these are true: the payee has been confirmed as a fraudster, and the amount is at least 1000 Taka.",
     {"all": [L("counterparty.confirmed_fraud", "eq", True), L("event.amount", "gte", 1000)]}, ("DECLINE", "MULE_ACTIVITY", True, True)),
    ("When it's an MFS cash-out and the account has made 2 or more MFS cash-outs in the 10 minutes before this one, hold it as mule activity. Keep checking the rest.",
     {"all": [L("event.type", "eq", "MFS_CASHOUT"), L("f.cashouts_10m", "gte", 2)]}, ("HOLD", "MULE_ACTIVITY", False, False)),
    ("If the largest MFS cash-out from this account in the 45 minutes before this one is 20000 Taka or more, hold it as mule activity and keep checking the rest.",
     L("f.cash_max_45m", "gte", 20000), None),
    ("If the total amount of transfers and logins by the same customer in the 60 minutes before this one is at least 50000, hold it as an account takeover and keep checking the rest.",
     L("f.cust_amt_60m", "gte", 50000), None),
    ("If the customer's account has been inactive for 365 days or more, and either the device is not equal to \"D-1\" or the customer's last password reset method is \"SMS_OTP\", decline it as a dormant reactivation and keep checking the rest.",
     {"all": [L("event.customer.last_active_days", "gte", 365),
              {"any": [L("event.device_id", "neq", "D-1"), L("f.last_reset_method", "eq", "SMS_OTP")]}]}, None),
    ("If the number of different accounts that sent transfers to this payee account in the 30 minutes before this one, including this one, is 3 or more, hold it as mule activity and keep checking the rest.",
     L("f.cp_senders_30m", "gte", 3), None),
    ("If any one of these is true: it is a login, it is a SIM swap, or it is a password reset, approve it with no fraud reason and don't check any further rules.",
     {"any": [L("event.type", "eq", "LOGIN"), L("event.type", "eq", "SIM_SWAP"), L("event.type", "eq", "PASSWORD_RESET")]}, None),
]


def _unk(c):
    if isinstance(c, dict):
        if str(c.get("fact", "")).startswith("unknown."):
            return {**c, "fact": "unknown.*"}
        return {k: _unk(v) for k, v in c.items()}
    if isinstance(c, list):
        return [_unk(x) for x in c]
    return c


@pytest.mark.parametrize("text,when,outcome", CASES, ids=[c[0][:60] for c in CASES])
def test_phrasing(text, when, outcome):
    got = fallback_parse(text)
    assert got is not None, "parser gave up"
    assert _unk(got["when"]) == _unk(when)
    if outcome:
        assert (got["then"]["decision"], got["then"]["reason"], got["then"]["freeze"], got["stop"]) == outcome
