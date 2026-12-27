"""Wires the payment system together and drives it step by step, deterministically.

Nothing runs in background threads: `step()` advances every component once, in a fixed order,
so a test (or the simulation) controls exactly what happens and can replay it from a seed.
"""

from __future__ import annotations

import random
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from paysys.bank import Bank, BankFaults
from paysys.broker import Broker, BrokerFaults
from paysys.clock import Clock, Ids
from paysys.reconciliation import reconcile
from paysys.relay import OutboxRelay
from paysys.service import TOPIC, PaymentService
from paysys.store import Store

CALLBACK_SECRET = b"whsec_test_only_not_a_real_secret"


@dataclass
class Faults:
    """Every injectable fault in one place. All zero = a well-behaved world."""

    bank: BankFaults = field(default_factory=BankFaults)
    broker: BrokerFaults = field(default_factory=BrokerFaults)
    relay_crash_before_mark: float = 0.0  # FM-05/06
    consumer_crash: float = 0.0  # FM-08: process but do not ack
    lose_callback_response: float = 0.0  # bank resends a callback whose response it never saw


class PaymentSystem:
    def __init__(self, path: str | Path | None = None, *, seed: int = 0,
                 faults: Faults | None = None):  # fmt: skip
        self.seed = seed
        self.faults = faults or Faults()
        self.rng = random.Random(seed)
        if path is None:
            self._tmp = tempfile.TemporaryDirectory(prefix="paysys-")
            path = Path(self._tmp.name) / "paysys.db"
        self.path = Path(path)
        self.clock = Clock()
        self.ids = Ids(seed)
        self.store = Store(self.path)
        self.broker = Broker(random.Random(self.rng.random()), self.faults.broker)
        self.bank = Bank(CALLBACK_SECRET, random.Random(self.rng.random()), self.faults.bank)
        self.service = PaymentService(self.store, self.bank, self.broker, self.clock, self.ids,
                                      CALLBACK_SECRET)  # fmt: skip
        self.relay = OutboxRelay(self.store, self.broker, self.clock,
                                 random.Random(self.rng.random()),
                                 self.faults.relay_crash_before_mark)  # fmt: skip
        self.callback_results: list[dict] = []
        # Where bank callbacks go. In-process by default; the e2e driver points it at the HTTP
        # endpoint so callbacks travel the same path as in production.
        self.deliver_callback = lambda body, sig: self.service.handle_bank_callback(body, sig)

    # -- driving -------------------------------------------------------------------------

    def step(self) -> None:
        """One tick of the world: publish outbox, run consumers, let the bank progress, deliver
        bank callbacks."""
        self.relay.run_once()
        for offset, event in self.broker.poll(TOPIC, "payouts"):
            done = self.service.process_payout_event(event)
            if done and not self._roll(self.faults.consumer_crash):
                self.broker.ack(TOPIC, "payouts", offset)
        for offset, event in self.broker.poll(TOPIC, "views"):
            self.service.project_view(event)
            if not self._roll(self.faults.consumer_crash):
                self.broker.ack(TOPIC, "views", offset)
        self.bank.tick()
        for body, sig in self.bank.pop_callbacks():
            self.callback_results.append(self.deliver_callback(body, sig))
            if self._roll(self.faults.lose_callback_response):
                self.bank.outbox.append((body, sig))  # bank retries the same callback
        self.clock.advance(1)

    def run_until_idle(self, max_steps: int = 200) -> int:
        """Step until nothing is left to do. Returns the steps taken; raises if it never settles
        (a livelock is a bug too)."""
        for n in range(1, max_steps + 1):
            self.step()
            if self.idle():
                return n
        raise RuntimeError(f"system not idle after {max_steps} steps (seed {self.seed})")

    def idle(self) -> bool:
        bank_busy = any(p.status == "accepted" for p in self.bank.payments.values())
        return (self.relay.pending() == 0 and self.broker.lag(TOPIC, "payouts") == 0
                and self.broker.lag(TOPIC, "views") == 0 and not bank_busy
                and not self.bank.outbox)  # fmt: skip

    def reconcile(self):
        return reconcile(self.store, self.bank)

    def restart(self) -> PaymentSystem:
        """Simulate a process crash and restart: a new process on the same database file.
        In-memory components (broker, bank) are external systems and survive."""
        self.store.close()
        self.store = Store(self.path)
        self.service = PaymentService(self.store, self.bank, self.broker, self.clock, self.ids,
                                      CALLBACK_SECRET)  # fmt: skip
        self.relay.store = self.store
        self.deliver_callback = lambda body, sig: self.service.handle_bank_callback(body, sig)
        return self

    def _roll(self, p: float) -> bool:
        return bool(p) and self.rng.random() < p
