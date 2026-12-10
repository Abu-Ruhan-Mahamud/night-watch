"""Per-night state and in-order delivery (Problem Statement §6, §8.4, Rule Language §1.8).

Baseline by the service-shell thread; owned by the ordering/ledger thread from here.

deliver(event) is called only with events that passed validation. It returns (status, body).
Ordering model:
  * Events are processed strictly in seq order, one at a time per night.
  * An event above a gap is buffered; the HTTP request waits for its turn.
  * Gap clock: a missing seq is given up gap_timeout_ms after the earliest arrival among the
    events buffered above it. After a give-up, every missing seq below the lowest buffered seq
    goes at once. If processing then hits a new gap whose later events already waited
    gap_timeout_ms, it is given up immediately (so a chain of gaps never adds 1.5 s per gap and
    blows the 8 s request timeout).
  * A given-up seq that arrives later gets 409 STALE_SEQ.
  * A duplicate (same seq, same payload ignoring received_at) gets the stored answer; an in-flight
    duplicate awaits the same result. Same seq, different payload: 409 PAYLOAD_MISMATCH.
"""
import asyncio
import json

from .ledger import Ledger
from . import pipeline


def fingerprint(ev):
    # GUESS: received_at may differ between copies of the same event, so it is ignored.
    return json.dumps({k: v for k, v in ev.items() if k != "received_at"}, sort_keys=True, ensure_ascii=False)


class Session:
    def __init__(self, session_id, config):
        self.id = session_id
        self.config = config
        self.ledger = Ledger(config["accounts"], config["hold_capacity_per_hour"])
        self.gap_timeout = config["gap_timeout_ms"] / 1000.0
        self.compiled = None          # live compiled ruleset (set by pipeline on SESSION_START)
        self.history = []             # processed valid events, seq order (raw dicts)
        self.events_by_seq = {}       # seq -> processed event
        self.responses = {}           # seq -> (status, body, fingerprint)
        self.buffered = {}            # seq -> (event, fingerprint, future)
        self.arrived = {}             # seq -> loop time the buffered event first arrived
        self.given_up = set()
        self.next_seq = 1
        self.confirmed_fraud = set()  # payee account ids confirmed FRAUD by analysts
        self.beneficiary_adds = {}    # (customer_id, payee_account_id) -> latest ts (datetime)
        self._draining = False
        self._timer = None
        self._last_give_up = float("-inf")

    async def deliver(self, ev):
        seq = ev["seq"]
        fp = fingerprint(ev)
        if seq in self.responses:
            status, body, fp0 = self.responses[seq]
            if fp0 != fp:
                return 409, {"error": "PAYLOAD_MISMATCH"}
            return status, body
        if seq in self.buffered:
            _, fp0, fut = self.buffered[seq]
            if fp0 != fp:
                return 409, {"error": "PAYLOAD_MISMATCH"}
            return await asyncio.shield(fut)
        if seq < self.next_seq:
            # GUESS: a seq below next_seq without a stored response was given up.
            return 409, {"error": "STALE_SEQ"}
        fut = asyncio.get_running_loop().create_future()
        self.buffered[seq] = (ev, fp, fut)
        self.arrived[seq] = asyncio.get_running_loop().time()
        await self._drain()
        return await asyncio.shield(fut)

    async def _drain(self):
        if self._draining:
            return
        self._draining = True
        try:
            while self.next_seq in self.buffered:
                seq = self.next_seq
                ev, fp, fut = self.buffered[seq]
                try:
                    status, body = await pipeline.process(self, ev)
                except Exception as e:  # never leave a request hanging
                    import traceback
                    traceback.print_exc()
                    status, body = 200, pipeline.ack()
                self.responses[seq] = (status, body, fp)
                del self.buffered[seq]
                self.arrived.pop(seq, None)
                self.next_seq += 1
                if not fut.done():
                    fut.set_result((status, body))
        finally:
            self._draining = False
        self._arm_timer()

    # After a give-up, the next gap still gets this much time, in case its events were only
    # delayed by our own load (waves are staggered by at most 100 ms).
    GRACE = 0.2

    def _gap_deadline(self):
        # GUESS: the gap clock for the missing next_seq starts at the earliest arrival of any event
        # buffered above it (they are all above it, since next_seq itself is not buffered).
        return max(min(self.arrived.values()) + self.gap_timeout, self._last_give_up + self.GRACE)

    def _arm_timer(self):
        if not self.buffered:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            return
        if self._timer is None or self._timer.done():
            loop = asyncio.get_running_loop()
            delay = max(0.0, self._gap_deadline() - loop.time())
            self._timer = loop.create_task(self._gap_wait(delay))

    async def _gap_wait(self, delay):
        await asyncio.sleep(delay)
        self._timer = None
        if self._draining:
            return  # the running drain re-arms the timer when it finishes
        if not self.buffered:
            return
        if self.next_seq in self.buffered:
            await self._drain()
            return
        loop = asyncio.get_running_loop()
        if loop.time() + 0.001 < self._gap_deadline():
            self._arm_timer()  # a newer gap than the one this timer was armed for
            return
        lowest = min(self.buffered)
        for s in range(self.next_seq, lowest):
            self.given_up.add(s)
        self.next_seq = lowest
        self._last_give_up = loop.time()
        await self._drain()
