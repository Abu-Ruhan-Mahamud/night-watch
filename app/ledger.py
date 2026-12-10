"""Per-night ledger: available balances, holds, freezes, hourly hold capacity (Problem Statement §10).

Baseline by the service-shell thread; owned by the ordering/ledger thread from here.
All amounts are whole Taka (Python ints, no overflow).
"""


class Ledger:
    def __init__(self, accounts, hold_capacity_per_hour):
        self.available = {a["account_id"]: a["balance"] for a in accounts}
        self.owner = {a["account_id"]: a["customer_id"] for a in accounts}
        self.frozen = set()
        self.cap = hold_capacity_per_hour
        self.cap_used = {}  # hour key "YYYY-MM-DDTHH" (Dhaka clock) -> holds used
        self.holds = {}  # seq -> {"account_id", "amount", "to": A- account or None, "open": bool}

    # --- queries
    def has_account(self, acct):
        return acct in self.available

    def balance(self, acct):
        return self.available[acct]

    def is_frozen(self, acct):
        return acct in self.frozen

    @staticmethod
    def hour_key(ts_dt):
        # ts already carries +06:00 (Dhaka). GUESS: if another offset ever appears, convert to +06:00.
        from datetime import timedelta, timezone
        d = ts_dt.astimezone(timezone(timedelta(hours=6)))
        return d.strftime("%Y-%m-%dT%H")

    def capacity_left(self, ts_dt):
        return self.cap_used.get(self.hour_key(ts_dt), 0) < self.cap

    def use_capacity(self, ts_dt):
        k = self.hour_key(ts_dt)
        self.cap_used[k] = self.cap_used.get(k, 0) + 1

    # --- effects
    def credit(self, acct, amount):
        self.available[acct] += amount

    def debit(self, acct, amount, internal_to=None):
        self.available[acct] -= amount
        if internal_to is not None and internal_to in self.available:
            self.available[internal_to] += amount

    def hold(self, seq, acct, amount, internal_to=None):
        self.available[acct] -= amount
        self.holds[seq] = {"account_id": acct, "amount": amount, "to": internal_to, "open": True}

    def freeze(self, acct):
        self.frozen.add(acct)

    def resolve_verdict(self, ref_seq, verdict):
        """Apply an analyst verdict to an open hold. No effect in every other case (§10.4)."""
        h = self.holds.get(ref_seq)
        if not h or not h["open"]:
            return
        h["open"] = False
        if verdict == "FRAUD":
            self.available[h["account_id"]] += h["amount"]
        elif verdict == "LEGIT" and h["to"] is not None and h["to"] in self.available:
            self.available[h["to"]] += h["amount"]
