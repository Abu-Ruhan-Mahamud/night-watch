"""Shared sentinel for facts that are missing (absent, not applicable, or undefined keyword).

None means the fact is present with JSON null; MISSING means it is not there at all.
Both are sent as null in the response's facts object.
"""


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

MONEY_OUT = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
MONEY_IN = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY = MONEY_OUT | MONEY_IN
