"""Feature edge cases (window ends, include-current, distinct, missing keys). python3 -m tests.run_features"""
import sys
sys.path.insert(0, ".")
from app.features import get_fact, FEATURES
from app.facts_api import MISSING

FAILS = []
def check(name, got, want):
    ok = got == want and type(got) is type(want)
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"  got {got!r} want {want!r}"))
    if not ok: FAILS.append(name)

class L:
    def balance(self, a): return 5000
class S:
    def __init__(self, h): self.history, self.ledger = h, L()

C = {"id": "C-1", "avg_monthly_out": 0, "home_geo": "Dhaka"}
def ev(seq, typ, hh, mm, ss=0, **kw):
    e = {"seq": seq, "type": typ, "ts": f"2026-12-10T{hh:02d}:{mm:02d}:{ss:02d}+06:00", "customer": C}
    e.update(kw); return e

h = [ev(1, "CARD_TXN", 22, 0, card_id="K", account_id="A", amount=50),
     ev(2, "CARD_TXN", 22, 10, card_id="K", account_id="A", amount=900),
     ev(3, "MFS_CASHOUT", 22, 15, account_id="A", amount=10000, agent_id="AG1", device_id="D"),
     ev(4, "MFS_CASHOUT", 22, 16, account_id="A", amount=10, agent_id=1, device_id="D"),
     ev(5, "LOGIN", 22, 17, device_id="D", success=False),
     ev(6, "BENEFICIARY_ADD", 22, 18, beneficiary={"account_id": "X-1"}),
     ev(7, "TRANSFER", 22, 19, account_id="A", amount=7, memo=None, counterparty={"account_id": "X-1", "first_seen": None}, device_id="D")]
s = S(h)
cur = ev(8, "CARD_TXN", 22, 20, card_id="K", account_id="A", amount=3000)
check("card_count_10m includes exact window start", get_fact(s, cur, "f.card_count_10m"), 1)
check("card_30m", get_fact(s, cur, "f.card_30m"), 2)
check("card_max_30m excludes current", get_fact(s, cur, "f.card_max_30m"), 900)
check("card_max_120m includes current", get_fact(s, cur, "f.card_max_120m"), 3000)
check("small_card_10m (<=100)", get_fact(s, cur, "f.small_card_10m"), 0)
check("out_sum_30m_inc includes current", get_fact(s, cur, "f.out_sum_30m_inc"), 50 + 900 + 10000 + 10 + 7 + 3000)
check("out_sum_15m excludes current", get_fact(s, cur, "f.out_sum_15m"), 900 + 10000 + 10 + 7)
check("mins_since_out", get_fact(s, cur, "f.mins_since_out"), 1)
check("card feature on a transfer (no card_id) is missing", get_fact(s, h[-1], "f.card_30m"), MISSING)
cash = ev(9, "MFS_CASHOUT", 22, 30, account_id="A", amount=5, agent_id="1", device_id="D")
check("agents_90m: 'AG1', 1, '1' are 3 distinct (types differ), current counts", get_fact(s, cash, "f.agents_90m"), 3)
check("dev_big_60m (>=10000)", get_fact(s, cash, "f.dev_big_60m"), 1)
check("dev_fail_30m", get_fact(s, cash, "f.dev_fail_30m"), 1)
check("last_memo null -> missing", get_fact(s, cash, "f.last_memo"), MISSING)
check("cash_max_45m", get_fact(s, cash, "f.cash_max_45m"), 10000)
tr = ev(10, "TRANSFER", 22, 40, account_id="A", amount=100, geo="Dhaka", device_id="D",
        counterparty={"account_id": "X-1", "first_seen": "2026-12-01"})
check("mins_since_beneficiary_add", get_fact(s, tr, "counterparty.mins_since_beneficiary_add"), 22)
check("first_seen_days", get_fact(s, tr, "counterparty.first_seen_days"), 9)
check("is_new false", get_fact(s, tr, "counterparty.is_new"), False)
check("senders_15m includes current", get_fact(s, tr, "f.senders_15m"), 1)
check("payers_60m excludes current", get_fact(s, tr, "f.payers_60m"), 1)
check("out_new_sum_90m", get_fact(s, tr, "f.out_new_sum_90m"), 7)
check("txn.geo_is_home", get_fact(s, tr, "txn.geo_is_home"), True)
check("amount pct with avg 0", get_fact(s, tr, "txn.amount_pct_of_monthly_avg"), 10000)
check("txn.hour", get_fact(s, tr, "txn.hour"), 22)
check("account.balance", get_fact(s, tr, "account.balance"), 5000)
check("built-in on non-money event missing", get_fact(s, h[4], "txn.hour"), MISSING)
check("unknown keyword missing", get_fact(s, tr, "f.risk_score"), MISSING)
check("undefined window missing", get_fact(s, tr, "f.out_count_45m"), MISSING)
check("feature count", len(FEATURES), 49)
print("FAILS:", len(FAILS), FAILS)
