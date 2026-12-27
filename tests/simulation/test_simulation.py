"""Deterministic simulation: random operations under random faults, every invariant after
every step (src: src/qa/simulation.py, docs/failure-modes.md)."""

from __future__ import annotations

import pytest

from paysys.bank import BankTimeout
from paysys.service import PaymentService
from qa import simulation

ALL_INV = [f"INV-{i:02d}" for i in range(1, 16)]  # check_all covers all 15, tenants included
SIM_FM = ["FM-01", "FM-03", "FM-04", "FM-05", "FM-06", "FM-07", "FM-08", "FM-09", "FM-10",
          "FM-11", "FM-12", "FM-13", "FM-15"]  # fmt: skip


@pytest.mark.p0
@pytest.mark.invariant(*ALL_INV)
@pytest.mark.failure_mode(*SIM_FM)
def test_simulated_world_keeps_every_money_invariant(sim_seed, request):
    res = simulation.run(sim_seed, operations=request.config.getoption("--sim-ops"))
    assert res.ok, res.report()


@pytest.mark.p0
def test_simulation_is_deterministic():
    """Same seed -> same operations, same outcome. Without this, a failure cannot be replayed."""
    a, b = simulation.run(1234, operations=80), simulation.run(1234, operations=80)
    assert a.trace == b.trace and a.stats == b.stats


@pytest.mark.p0
def test_simulation_catches_a_planted_money_bug(monkeypatch):
    """Self-test: treat a bank timeout as a failure (release the funds). The bank may already
    have paid, so money is lost. The simulator must find it within a few seeds."""
    original = PaymentService.process_payout_event

    def buggy(self, event):
        try:
            return original(self, event)
        except BankTimeout:  # pragma: no cover - the original never raises it
            raise

    def release_on_timeout(self, event):
        submit = self.bank.submit

        def flaky_submit(*a, **k):
            try:
                return submit(*a, **k)
            except BankTimeout:
                return "rejected"  # the bug: an unknown outcome treated as a refusal

        self.bank.submit = flaky_submit
        try:
            return buggy(self, event)
        finally:
            self.bank.submit = submit

    monkeypatch.setattr(PaymentService, "process_payout_event", release_on_timeout)
    found = [r for r in (simulation.run(s, operations=120) for s in range(30)) if not r.ok]
    assert found, "the simulator missed a money-losing bug"
    kinds = {v.invariant for r in found for v in r.violations}
    assert kinds & {"INV-08", "INV-11", "INV-10"}, kinds
