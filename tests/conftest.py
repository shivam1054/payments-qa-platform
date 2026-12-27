"""Shared fixtures. Every test builds its own world: no shared mutable state, safe under
-n auto and random order. The layer marker is added from the folder name."""

from __future__ import annotations

import itertools
import os
from pathlib import Path

import pytest
from hypothesis import HealthCheck, settings

from paysys.system import Faults, PaymentSystem
from qa.invariants import assert_healthy

# Hypothesis profiles. "ci" (default) is derandomized: the same examples every run, so a red
# run is a real regression and a mutant is killed for a reason, never by luck. "deep" (nightly)
# explores fresh random examples at depth; a failure prints the example to pin as a test.
settings.register_profile("ci", derandomize=True, deadline=None, print_blob=True,
                          suppress_health_check=[HealthCheck.too_slow])  # fmt: skip
settings.register_profile("deep", max_examples=2_000, deadline=None, print_blob=True,
                          suppress_health_check=[HealthCheck.too_slow])  # fmt: skip
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))

LAYERS = {"unit", "component", "integration", "contract", "property", "simulation", "e2e",
          "security", "performance", "guards"}  # fmt: skip
IBAN = "DE89370400440532013000"


def pytest_addoption(parser):
    g = parser.getgroup("simulation")
    g.addoption("--seed", type=int, default=None, help="replay one simulation seed")
    g.addoption("--sim-seeds", type=int, default=50, help="how many seeds (nightly: thousands)")
    g.addoption("--sim-ops", type=int, default=120, help="operations per run (nightly: 400)")
    g.addoption("--sim-start", type=int, default=0, help="first seed (nightly rotates this)")


def pytest_generate_tests(metafunc):
    if "sim_seed" in metafunc.fixturenames:
        cfg = metafunc.config
        one = cfg.getoption("--seed")
        start = cfg.getoption("--sim-start")
        seeds = [one] if one is not None else list(range(start, start + cfg.getoption("--sim-seeds")))
        metafunc.parametrize("sim_seed", seeds, ids=[f"seed{s}" for s in seeds])


def pytest_collection_modifyitems(config, items):
    for item in items:
        layer = Path(str(item.fspath)).parent.name
        if layer in LAYERS:
            item.add_marker("guard" if layer == "guards" else layer)
            item.user_properties.append(("layer", layer))
        for name in ("invariant", "failure_mode", "jira"):
            for m in item.iter_markers(name):
                for v in m.args:
                    item.user_properties.append((name, v))
        prio = next((p for p in ("p0", "p1", "p2") if item.get_closest_marker(p)), None)
        if prio:
            item.user_properties.append(("priority", prio))


@pytest.fixture
def system(tmp_path) -> PaymentSystem:
    """A fresh, well-behaved system on its own database file."""
    return PaymentSystem(tmp_path / "paysys.db")


@pytest.fixture
def faulty(tmp_path):
    """Factory: a system with the faults you ask for."""

    def make(faults: Faults, seed: int = 7) -> PaymentSystem:
        return PaymentSystem(tmp_path / f"paysys-{seed}.db", seed=seed, faults=faults)

    return make


_keys = itertools.count()


def key() -> str:
    return f"idem-{next(_keys)}"


class World:
    """Small helper for component and integration tests: one tenant, funded accounts."""

    def __init__(self, system: PaymentSystem):
        self.s, self.svc = system, system.service
        self.tenant = self.svc.create_tenant()
        self._refs = itertools.count()

    def account(self, funded: int = 0) -> str:
        aid = self.svc.open_account(self.tenant.id)["id"]
        if funded:
            self.s.bank.receive_deposit(f"ref-{aid}-{next(self._refs)}", aid, funded)
            self.s.run_until_idle()
        return aid

    def balance(self, aid: str) -> int:
        return int(self.svc.get_account(self.tenant.id, aid)["balance_minor"])

    def payout(self, aid: str, amount: int, idem: str | None = None) -> tuple[int, dict]:
        return self.svc.create_transfer(self.tenant.id, idem or key(), {
            "kind": "payout", "source_account_id": aid, "amount_minor": str(amount),
            "destination_iban": IBAN})  # fmt: skip

    def internal(self, src: str, dst: str, amount: int, idem: str | None = None) -> tuple[int, dict]:
        return self.svc.create_transfer(self.tenant.id, idem or key(), {
            "kind": "internal", "source_account_id": src, "destination_account_id": dst,
            "amount_minor": str(amount)})  # fmt: skip

    def status(self, tid: str) -> str:
        return self.svc.get_transfer(self.tenant.id, tid)["status"]

    def healthy(self, at_rest: bool = False) -> None:
        assert_healthy(self.s, at_rest=at_rest)


@pytest.fixture
def world(system) -> World:
    return World(system)


@pytest.fixture
def faulty_world(faulty):
    return lambda faults, seed=7: World(faulty(faults, seed))
