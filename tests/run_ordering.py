"""Ordering + ledger tests, in-process (no HTTP). Run from the nightwatch folder:
    python3 -m tests.run_ordering
Uses tests/stub_rules.py (rules given in compiled form) so it does not depend on the English compiler.
"""
import asyncio
import copy
import sys
import time

sys.path.insert(0, ".")
from app import pipeline, session as session_mod  # noqa: E402
from tests import stub_rules  # noqa: E402

pipeline.rules = stub_rules  # compiled-form rules only, independent of the real compiler

FAILS = []


def check(name, got, want):
    ok = got == want
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else f"\n     got  {got}\n     want {want}"))
    if not ok:
        FAILS.append(name)


CUST = {"id": "C-1", "segment": "GENERAL", "age_band": "26-35", "account_age_days": 100,
        "last_active_days": 1, "avg_monthly_out": 10000, "home_geo": "Dhaka"}
CUST2 = dict(CUST, id="C-2")

RULES = {"version": "T", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": [
    {"id": "R-FRAUDPAYEE", "priority": 1, "enabled": True,
     "when": {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True},
     "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False}, "stop": True},
    {"id": "R-SCAM", "priority": 5, "enabled": True,
     "when": {"fact": "event.memo", "op": "contains_any", "value": ["scam"]},
     "then": {"decision": "DECLINE", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": True}, "stop": True},
    {"id": "R-BIG", "priority": 10, "enabled": True,
     "when": {"fact": "event.amount", "op": "gte", "value": 5000},
     "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}, "stop": False},
]}


def ts(h, m, s=0):
    day = 10 if h >= 12 else 11
    return f"2026-12-{day:02d}T{h:02d}:{m:02d}:{s:02d}+06:00"


class Night:
    def __init__(self, sid, accounts, cap=5, rules=RULES):
        self.sid = sid
        self.start = {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": ts(22, 0),
                      "received_at": ts(22, 0),
                      "config": {"night_start": ts(22, 0), "night_end": ts(4, 0),
                                 "hold_capacity_per_hour": cap, "gap_timeout_ms": 1500,
                                 "accounts": accounts, "rules": rules}}
        self.s = session_mod.Session(sid, self.start["config"])

    def ev(self, seq, typ, t, **kw):
        e = {"session_id": self.sid, "seq": seq, "type": typ, "ts": t, "received_at": t}
        e.update(kw)
        return e

    def transfer(self, seq, t, amt, acct="A-1", cust=CUST, cp="X-9", rail="NPSB", memo=None, first_seen=None):
        return self.ev(seq, "TRANSFER", t, customer=cust, account_id=acct, amount=amt, rail=rail,
                       device_id="D-1", geo="Dhaka", memo=memo,
                       counterparty={"account_id": cp, "bank": "B", "name": "N", "first_seen": first_seen})

    def bill(self, seq, t, amt, acct="A-1", cust=CUST):
        return self.ev(seq, "BILL_PAY", t, customer=cust, account_id=acct, amount=amt, biller_category="GAS")

    def login(self, seq, t, ok=False):
        return self.ev(seq, "LOGIN", t, customer=CUST, device_id="D-1", geo="Dhaka", success=ok)

    def verdict(self, seq, t, ref, v):
        return self.ev(seq, "ANALYST_VERDICT", t, ref_seq=ref, verdict=v)

    def salary(self, seq, t, amt, acct="A-1", cust=CUST):
        return self.ev(seq, "SALARY_CREDIT", t, customer=cust, account_id=acct, amount=amt, source="ACME")

    async def send(self, e):
        return await self.s.deliver(copy.deepcopy(e))

    async def wave(self, events, stagger=0.05):
        """Send events concurrently, `stagger` seconds apart, return results in send order."""
        async def one(i, e):
            await asyncio.sleep(i * stagger)
            return await self.send(e)
        return await asyncio.gather(*(one(i, e) for i, e in enumerate(events)))


ACC1 = [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
        {"account_id": "A-2", "customer_id": "C-2", "balance": 1000}]


async def test_ooo():
    n = Night("O1", ACC1)
    await n.send(n.start)
    e2, e3, e4 = n.login(2, ts(22, 1)), n.login(3, ts(22, 2)), n.transfer(4, ts(22, 3), 100)
    t0 = time.monotonic()
    r = await n.wave([e4, e3, e2])
    check("ooo wave answered without waiting for a timeout", time.monotonic() - t0 < 0.5, True)
    check("ooo wave all 200", [x[0] for x in r], [200, 200, 200])
    check("history in seq order", [e["seq"] for e in n.s.history], [1, 2, 3, 4])


async def test_drop_and_stale():
    n = Night("O2", ACC1)
    await n.send(n.start)
    await n.send(n.login(2, ts(22, 1)))
    t0 = time.monotonic()
    r = await n.wave([n.transfer(4, ts(22, 3), 100), n.transfer(5, ts(22, 4), 100)])
    dt = time.monotonic() - t0
    check("drop: waits about gap timeout (1.4-2.0 s)", 1.4 <= dt <= 2.0, True)
    check("drop: later events processed", [x[1]["decision"] for x in r], ["APPROVE", "APPROVE"])
    check("drop: late copy is STALE_SEQ", await n.send(n.login(3, ts(22, 2))), (409, {"error": "STALE_SEQ"}))
    check("drop: given-up seq not in history", [e["seq"] for e in n.s.history], [1, 2, 4, 5])
    check("drop: late copy again still STALE_SEQ", (await n.send(n.login(3, ts(22, 2))))[0], 409)


async def test_two_drops_one_wave():
    n = Night("O3", ACC1)
    await n.send(n.start)
    t0 = time.monotonic()
    # 2 and 4 are lost; 3, 5, 6 arrive
    r = await n.wave([n.login(3, ts(22, 2)), n.login(5, ts(22, 4)), n.login(6, ts(22, 5))])
    dt = time.monotonic() - t0
    check("two drops: all answered", [x[0] for x in r], [200, 200, 200])
    check("two drops: done well inside 8 s (< 2.3 s)", dt < 2.3, True)
    check("two drops: history", [e["seq"] for e in n.s.history], [1, 3, 5, 6])


async def test_chain_of_drops_under_8s():
    n = Night("O4", ACC1)
    await n.send(n.start)
    t0 = time.monotonic()
    evs = [n.login(s, ts(22, s)) for s in range(3, 30, 2)]  # every even seq lost (14 gaps)
    r = await n.wave(evs, stagger=0.01)
    dt = time.monotonic() - t0
    check("14 gaps in one wave: all answered", all(x[0] == 200 for x in r), True)
    check(f"14 gaps in one wave: < 8 s (took {dt:.1f} s)", dt < 8, True)


async def test_duplicates():
    n = Night("D1", ACC1)
    await n.send(n.start)
    e2 = n.transfer(2, ts(22, 1), 6000)
    first = await n.send(e2)
    check("dup: first is HOLD", first[1]["decision"], "HOLD")
    # change rules so a re-evaluation would differ
    upd = n.ev(3, "RULES_UPDATE", ts(22, 2), rules={"version": "U", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []})
    await n.send(upd)
    again = await n.send(e2)
    check("dup: replays first answer after a rules change", again, first)
    e2b = dict(e2, received_at=ts(22, 1, 30))
    check("dup: different received_at still a duplicate", await n.send(e2b), first)
    e2c = dict(e2, amount=6001)
    check("dup: different payload -> PAYLOAD_MISMATCH", await n.send(e2c), (409, {"error": "PAYLOAD_MISMATCH"}))
    check("dup: balance only debited once", n.s.ledger.balance("A-1"), 94000)
    # in-flight duplicate: seq 5 buffered behind missing 4
    e5 = n.bill(5, ts(22, 4), 10)
    r = await n.wave([e5, e5, n.bill(4, ts(22, 3), 10), e5])
    check("dup: in-flight copies share one answer", r[0] == r[1] == r[3] and r[0][0] == 200, True)
    check("dup: in-flight processed once", [e["seq"] for e in n.s.history].count(5), 1)
    check("dup: SESSION_START duplicate replays ACK", (await n.send(n.start))[1]["decision"], "ACK")


async def test_422_duplicate():
    n = Night("D2", ACC1)
    await n.send(n.start)
    bad = n.ev(2, "RULES_UPDATE", ts(22, 1), rules={"version": "B", "default": {"decision": "APPROVE", "reason": "NONE"},
                                                     "rules": [{"id": "X", "priority": 1, "enabled": True, "text": "gibberish"}]})
    r1 = await n.send(bad)
    check("422 on uncompilable update", r1, (422, {"error": "COMPILATION_FAILED"}))
    check("422 duplicate replays 422", await n.send(bad), r1)
    r3 = await n.send(n.transfer(3, ts(22, 2), 6000))
    check("422: previous ruleset stays live", r3[1]["matched_rules"], ["R-BIG"])


async def test_ledger_holds_and_verdicts():
    n = Night("L1", ACC1)
    await n.send(n.start)
    L = n.s.ledger
    r = await n.send(n.transfer(2, ts(22, 1), 6000, rail="INTERNAL", cp="A-2"))
    check("hold: decision", r[1]["decision"], "HOLD")
    check("hold: balance_after reserves", r[1]["balance_after"], 94000)
    check("hold: receiver not yet credited", L.balance("A-2"), 1000)
    r = await n.send(n.transfer(3, ts(22, 2), 100, rail="INTERNAL", cp="A-2"))
    check("approve internal: sender", r[1]["balance_after"], 93900)
    check("approve internal: receiver credited now", L.balance("A-2"), 1100)
    await n.send(n.verdict(4, ts(22, 3), 2, "LEGIT"))
    check("LEGIT: sender stays debited", L.balance("A-1"), 93900)
    check("LEGIT: receiver credited", L.balance("A-2"), 7100)
    await n.send(n.verdict(5, ts(22, 4), 2, "FRAUD"))
    check("repeat verdict on resolved hold: no money effect", (L.balance("A-1"), L.balance("A-2")), (93900, 7100))
    r = await n.send(n.transfer(6, ts(22, 5), 7000))
    check("second hold", r[1]["balance_after"], 86900)
    await n.send(n.verdict(7, ts(22, 6), 6, "FRAUD"))
    check("FRAUD: reservation released", L.balance("A-1"), 93900)
    await n.send(n.verdict(8, ts(22, 7), 3, "FRAUD"))
    check("verdict on an approved event: no money effect", L.balance("A-1"), 93900)
    await n.send(n.verdict(9, ts(22, 8), 50, "FRAUD"))
    check("verdict on a future seq: no effect", L.balance("A-1"), 93900)
    # FRAUD on transfer 6 (to X-9) confirms the payee; a later transfer to X-9 reads it
    r = await n.send(n.transfer(10, ts(22, 9), 50))
    check("confirmed fraud payee -> rule fires", (r[1]["matched_rules"], r[1]["facts"].get("counterparty.confirmed_fraud")),
          (["R-FRAUDPAYEE"], True))
    r = await n.send(n.transfer(11, ts(22, 10), 50, cp="X-8"))
    check("other payee not confirmed", r[1]["facts"].get("counterparty.confirmed_fraud"), False)
    # FRAUD verdict on an APPROVED transfer (seq 11, payee X-8) still confirms the payee
    await n.send(n.verdict(12, ts(22, 11), 11, "FRAUD"))
    r = await n.send(n.transfer(13, ts(22, 12), 50, cp="X-8"))
    check("FRAUD on an approved transfer confirms payee", r[1]["matched_rules"], ["R-FRAUDPAYEE"])
    # verdict that arrives before its transfer was processed (future at that time) never confirms
    n2 = Night("L1b", ACC1)
    await n2.send(n2.start)
    await n2.send(n2.verdict(2, ts(22, 1), 3, "FRAUD"))
    await n2.send(n2.transfer(3, ts(22, 2), 50, cp="X-7"))
    r = await n2.send(n2.transfer(4, ts(22, 3), 50, cp="X-7"))
    check("verdict about a future seq does not confirm the payee", r[1]["facts"].get("counterparty.confirmed_fraud"), False)


async def test_capacity():
    n = Night("C1", ACC1, cap=1)
    await n.send(n.start)
    r1 = await n.send(n.transfer(2, ts(22, 10), 6000))
    r2 = await n.send(n.transfer(3, ts(22, 50), 6000))
    check("cap: first hold", r1[1]["decision"], "HOLD")
    check("cap: second becomes APPROVE", (r2[1]["decision"], r2[1]["reason_codes"], r2[1]["matched_rules"]),
          ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R-BIG"]))
    check("cap: approved one is debited", r2[1]["balance_after"], 88000)
    await n.send(n.verdict(4, ts(22, 55), 2, "FRAUD"))
    r3 = await n.send(n.transfer(5, ts(22, 59, 59), 6000, cp="X-5"))
    check("cap: resolving a hold gives no capacity back", r3[1]["reason_codes"], ["HOLD_CAPACITY_EXCEEDED"])
    r4 = await n.send(n.transfer(6, ts(23, 0), 6000, cp="X-5"))
    check("cap: next Dhaka hour has capacity again", r4[1]["decision"], "HOLD")
    n0 = Night("C0", ACC1, cap=0)
    await n0.send(n0.start)
    r = await n0.send(n0.transfer(2, ts(22, 10), 6000))
    check("cap 0: never holds", r[1]["reason_codes"], ["HOLD_CAPACITY_EXCEEDED"])


async def test_freeze_and_funds():
    n = Night("F1", ACC1)
    await n.send(n.start)
    r = await n.send(n.transfer(2, ts(22, 1), 2000, acct="A-2", cust=CUST2))
    check("funds: insufficient", (r[1]["decision"], r[1]["reason_codes"], r[1]["matched_rules"], r[1]["balance_after"]),
          ("DECLINE", ["INSUFFICIENT_FUNDS"], [], 1000))
    r = await n.send(n.transfer(3, ts(22, 2), 100, memo="this is a SCAM"))
    check("freeze: action", r[1]["actions"], [{"type": "FREEZE", "account_id": "A-1"}])
    check("freeze: balance unchanged", r[1]["balance_after"], 100000)
    r = await n.send(n.bill(4, ts(22, 3), 10))
    check("frozen: later out declined", (r[1]["decision"], r[1]["reason_codes"], r[1]["actions"]),
          ("DECLINE", ["ACCOUNT_FROZEN"], []))
    r = await n.send(n.salary(5, ts(22, 4), 500))
    check("frozen: money in still credited", (r[1]["decision"], r[1]["balance_after"]), ("APPROVE", 100500))
    r = await n.send(n.transfer(6, ts(22, 5), 100, acct="A-2", cust=CUST2, rail="INTERNAL", cp="A-1"))
    check("internal into frozen account credits it", n.s.ledger.balance("A-1"), 100600)


async def test_rush():
    acc = [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}]
    n = Night("R1", acc, rules={"version": "x", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []})
    await n.send(n.start)
    evs = [n.bill(s, ts(22, 1, s), 300) for s in range(2, 32)]
    import random
    random.seed(7)
    random.shuffle(evs)
    r = await n.wave(evs, stagger=0)
    by_seq = {e["seq"]: x for e, x in zip(evs, r)}
    approved = [s for s in sorted(by_seq) if by_seq[s][1]["decision"] == "APPROVE"]
    check("rush: first 3 in seq order approved, rest declined", approved, [2, 3, 4])
    check("rush: final balance", n.s.ledger.balance("A-1"), 100)


async def test_isolation():
    a, b = Night("I1", ACC1), Night("I2", ACC1)
    await a.send(a.start)
    await b.send(b.start)
    await a.send(a.transfer(2, ts(22, 1), 100))
    check("isolation: other night untouched", b.s.ledger.balance("A-1"), 100000)


async def main():
    tests = [test_ooo, test_drop_and_stale, test_two_drops_one_wave, test_chain_of_drops_under_8s, test_duplicates,
             test_422_duplicate, test_ledger_holds_and_verdicts, test_capacity, test_freeze_and_funds, test_rush,
             test_isolation]
    # independent nights run concurrently, like the grader
    await asyncio.gather(*(t() for t in tests))
    print("FAILS:", len(FAILS), FAILS)


if __name__ == "__main__":
    asyncio.run(main())
