"""Correctness under concurrent load, plus a throughput floor that catches big regressions.
(Absolute speed is not the point here: a reference system on SQLite. The point is that load
never breaks money rules.)"""

from __future__ import annotations

import random
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from paysys.system import PaymentSystem
from qa.invariants import assert_healthy
from tests.conftest import World


@pytest.mark.p0
@pytest.mark.invariant("INV-02", "INV-03", "INV-04", "INV-06")
@pytest.mark.failure_mode("FM-02", "FM-04")
def test_mixed_concurrent_load_keeps_every_invariant(tmp_path):
    s = PaymentSystem(tmp_path / "db.sqlite")
    w = World(s)
    accts = [w.account(funded=20_000) for _ in range(6)]
    rng = random.Random(42)
    plan = []
    for _ in range(240):
        src = rng.choice(accts)
        key = f"load-{rng.randint(0, 180)}"  # ~25% of keys repeat: concurrent retries
        if rng.random() < 0.5:
            plan.append(
                ("internal", src, rng.choice([a for a in accts if a != src]), rng.choice([100, 2_500]), key)
            )
        else:
            plan.append(("payout", src, None, rng.choice([100, 5_000]), key))
    results = []

    def go(op):
        kind, src, dst, amount, key = op
        try:
            r = (
                w.internal(src, dst, amount, idem=key)
                if kind == "internal"
                else w.payout(src, amount, idem=key)
            )
            return r[0]
        except Exception as e:  # noqa: BLE001
            return getattr(e, "status", 500)

    with ThreadPoolExecutor(16) as pool:
        results = list(pool.map(go, plan))
    assert 500 not in results
    s.run_until_idle(max_steps=500)
    assert_healthy(s, at_rest=True)


@pytest.mark.p2
def test_throughput_floor(tmp_path):
    s = PaymentSystem(tmp_path / "db.sqlite")
    w = World(s)
    a, b = w.account(funded=10_000_000), w.account()
    n, start = 400, time.perf_counter()
    for i in range(n):
        w.internal(a, b, 1, idem=f"tp-{i}")
    rate = n / (time.perf_counter() - start)
    assert rate > 100, f"{rate:.0f} transfers/s is below the floor of 100/s"
    assert w.balance(b) == n
