"""Stateful model-based test: Hypothesis drives random client operations and bank events;
a tiny reference model (plain Python, no ledger) says what every balance and every answer
must be. After every step the system must agree with the model and pass every invariant.
Hypothesis shrinks any failure to the shortest sequence that reproduces it."""

from __future__ import annotations

import itertools

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from paysys.bank import BankFaults
from paysys.money import fee_for
from paysys.service import PAYOUT_FEE, ApiError
from paysys.system import Faults, PaymentSystem
from qa.invariants import check_all

IBAN = "DE89370400440532013000"
AMOUNTS = st.sampled_from([1, 50, 999, 5_000, 20_000, 75_000])


class PaymentsModel(RuleBasedStateMachine):
    """Model: available(acct) = deposits + internal in - internal out
    - sum(amount + fee) of its payouts that are not failed or returned."""

    @initialize(reject=st.sampled_from([0.0, 0.3]), ret=st.sampled_from([0.0, 0.3]),
                timeout=st.sampled_from([0.0, 0.3]), dup=st.sampled_from([0.0, 0.5]))  # fmt: skip
    def setup(self, reject, ret, timeout, dup):
        self.s = PaymentSystem(seed=1, faults=Faults(bank=BankFaults(
            reject=reject, return_after_settle=ret, timeout_before=timeout, timeout_after=timeout,
            duplicate_callback=dup)))  # fmt: skip
        self.t = self.s.service.create_tenant()
        self.accts = [self.s.service.open_account(self.t.id)["id"] for _ in range(3)]
        self.deposits = dict.fromkeys(self.accts, 0)
        self.internal = dict.fromkeys(self.accts, 0)
        self.payouts: dict[str, str] = {}  # transfer id -> source account
        self.sent: list[tuple[str, dict, tuple]] = []
        self.n = itertools.count()

    def available(self, acct: str) -> int:
        held = 0
        for tid, src in self.payouts.items():
            t = self.s.service.get_transfer(self.t.id, tid)
            if src == acct and t["status"] not in ("failed", "returned"):
                held += int(t["amount_minor"]) + int(t["fee_minor"])
        return self.deposits[acct] + self.internal[acct] - held

    @rule(i=st.integers(0, 2), amount=AMOUNTS)
    def deposit(self, i, amount):
        self.s.bank.receive_deposit(f"d{next(self.n)}", self.accts[i], amount)
        self.s.run_until_idle(max_steps=500)
        self.deposits[self.accts[i]] += amount

    @rule(i=st.integers(0, 2), j=st.integers(0, 2), amount=AMOUNTS)
    def internal_transfer(self, i, j, amount):
        src, dst = self.accts[i], self.accts[j]
        body = {"kind": "internal", "source_account_id": src, "destination_account_id": dst,
                "amount_minor": str(amount)}  # fmt: skip
        key = f"k{next(self.n)}"
        if src == dst:
            try:
                self.s.service.create_transfer(self.t.id, key, body)
                raise AssertionError("a transfer to the same account was accepted")
            except ApiError as e:
                assert e.code == "validation"
            return
        expect_ok = self.available(src) >= amount
        code, resp = self.s.service.create_transfer(self.t.id, key, body)
        assert (code == 201) == expect_ok, (code, resp, self.available(src))
        if code == 201:
            self.internal[src] -= amount
            self.internal[dst] += amount
        self.sent.append((key, body, (code, resp)))

    @rule(i=st.integers(0, 2), amount=AMOUNTS)
    def payout(self, i, amount):
        src = self.accts[i]
        body = {"kind": "payout", "source_account_id": src, "amount_minor": str(amount),
                "destination_iban": IBAN}  # fmt: skip
        key = f"k{next(self.n)}"
        expect_ok = self.available(src) >= amount + fee_for(amount, **PAYOUT_FEE)
        code, resp = self.s.service.create_transfer(self.t.id, key, body)
        assert (code == 202) == expect_ok, (code, resp, self.available(src))
        if code == 202:
            self.payouts[resp["id"]] = src
        self.sent.append((key, body, (code, resp)))

    @precondition(lambda self: self.sent)
    @rule(data=st.data())
    def retry(self, data):
        key, body, (code, resp) = data.draw(st.sampled_from(self.sent))
        again = self.s.service.create_transfer(self.t.id, key, body)
        assert again[0] == code
        assert {k: v for k, v in again[1].items() if k != "replayed"} == resp

    @rule()
    def world_step(self):
        self.s.step()

    @invariant()
    def matches_model_and_invariants(self):
        if not hasattr(self, "s"):
            return
        for a in self.accts:
            got = int(self.s.service.get_account(self.t.id, a)["balance_minor"])
            assert got == self.available(a), (a, got, self.available(a))
        violations = check_all(self.s)
        assert not violations, violations

    def teardown(self):
        if hasattr(self, "s"):
            self.s.faults.bank.timeout_before = self.s.faults.bank.timeout_after = 0
            self.s.faults.bank.return_after_settle = 0
            self.s.run_until_idle(max_steps=500)
            assert not check_all(self.s, at_rest=True), check_all(self.s, at_rest=True)


TestPaymentsModel = PaymentsModel.TestCase
TestPaymentsModel.settings = settings(max_examples=40, stateful_step_count=30, deadline=None,
                                      suppress_health_check=[HealthCheck.too_slow])  # fmt: skip
for _mark in (pytest.mark.p0, pytest.mark.invariant("INV-02", "INV-04", "INV-06", "INV-08", "INV-11"),
              pytest.mark.failure_mode("FM-01", "FM-11", "FM-12")):  # fmt: skip
    _mark(TestPaymentsModel)
