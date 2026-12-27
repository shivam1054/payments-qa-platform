"""Real persistence, outbox -> broker -> consumers, crash/restart and races between threads
(src: docs/failure-modes.md FM-02, FM-04..FM-08, FM-16)."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from paysys.broker import BrokerFaults
from paysys.reconciliation import Break
from paysys.service import TOPIC
from paysys.system import Faults, PaymentSystem
from qa.invariants import assert_healthy
from tests.conftest import IBAN, World


@pytest.mark.p0
@pytest.mark.failure_mode("FM-05")
@pytest.mark.invariant("INV-13", "INV-11")
def test_crash_after_commit_before_publish_loses_nothing(tmp_path):
    s = PaymentSystem(tmp_path / "db.sqlite")
    w = World(s)
    a = w.account(funded=50_000)
    _, t = w.payout(a, 10_000)  # committed with its outbox row; the process dies before the relay runs
    assert s.relay.pending() == 1
    s.restart()  # a new process on the same database
    s.run_until_idle()
    assert w.svc is not s.service  # the old service object is gone...
    assert s.service.get_transfer(w.tenant.id, t["id"])["status"] == "settled"  # ...nothing was lost
    assert_healthy(s, at_rest=True)


@pytest.mark.p0
@pytest.mark.failure_mode("FM-06")
@pytest.mark.invariant("INV-07", "INV-13")
def test_event_published_twice_is_applied_once(faulty_world):
    w = faulty_world(Faults(relay_crash_before_mark=0.5, broker=BrokerFaults(duplicate_publish=1.0)))
    a = w.account(funded=100_000)
    for _ in range(5):
        w.payout(a, 1_000)
    w.s.run_until_idle()
    assert (
        len(w.s.broker.topics[TOPIC]) > w.s.store.read().execute("SELECT COUNT(*) FROM outbox").fetchone()[0]
    )
    assert all(p.times_paid == 1 for p in w.s.bank.payments.values())
    w.healthy(at_rest=True)


@pytest.mark.p0
@pytest.mark.failure_mode("FM-08")
def test_consumer_crash_before_ack_is_redelivered_and_idempotent(faulty_world):
    w = faulty_world(Faults(consumer_crash=0.6))
    a = w.account(funded=100_000)
    ids = [w.payout(a, 2_000)[1]["id"] for _ in range(4)]
    w.s.run_until_idle()
    assert all(w.status(i) == "settled" for i in ids)
    w.healthy(at_rest=True)


@pytest.mark.p0
@pytest.mark.failure_mode("FM-04")
@pytest.mark.invariant("INV-04")
def test_parallel_payouts_never_overdraw(tmp_path):
    """20 threads, each with its own DB connection, race for one balance of 10 payouts."""
    s = PaymentSystem(tmp_path / "db.sqlite")
    w = World(s)
    a = w.account(funded=10 * (1_000 + 26))  # exactly 10 payouts of 1,000 + fee 26
    barrier = threading.Barrier(20)

    def go(i: int) -> int:
        barrier.wait()
        return w.payout(a, 1_000, idem=f"race-{i}")[0]

    with ThreadPoolExecutor(20) as pool:
        codes = list(pool.map(go, range(20)))
    assert codes.count(202) == 10 and codes.count(422) == 10, codes
    assert w.balance(a) == 0
    s.run_until_idle()
    assert_healthy(s, at_rest=True)


@pytest.mark.p0
@pytest.mark.failure_mode("FM-02")
@pytest.mark.invariant("INV-06")
def test_same_key_sent_concurrently_creates_one_transfer(tmp_path):
    s = PaymentSystem(tmp_path / "db.sqlite")
    w = World(s)
    a = w.account(funded=100_000)
    barrier = threading.Barrier(10)

    def go(_: int) -> str:
        barrier.wait()
        return w.payout(a, 1_000, idem="same-key")[1]["id"]

    with ThreadPoolExecutor(10) as pool:
        ids = set(pool.map(go, range(10)))
    assert len(ids) == 1
    assert s.store.read().execute("SELECT COUNT(*) FROM transfers WHERE kind='payout'").fetchone()[0] == 1
    s.run_until_idle()
    assert_healthy(s, at_rest=True)


@pytest.mark.p0
@pytest.mark.failure_mode("FM-16")
@pytest.mark.invariant("INV-08")
def test_reconciliation_reports_breaks_and_never_edits_the_ledger(world):
    a = world.account(funded=50_000)
    _, t = world.payout(a, 10_000)
    world.s.run_until_idle()
    assert world.s.reconcile() == []
    # The bank pays something we never sent, and claims our payout twice.
    from paysys.bank import BankPayment

    world.s.bank.payments["xfer_ghost"] = BankPayment("xfer_ghost", 999, IBAN, "settled", times_paid=1)
    world.s.bank.payments[t["id"]].times_paid = 2
    entries_before = world.s.store.read().execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    kinds = {b.kind for b in world.s.reconcile()}
    assert {"missing_in_ledger", "double_payout", "external_balance"} <= kinds
    assert world.s.store.read().execute("SELECT COUNT(*) FROM entries").fetchone()[0] == entries_before
    assert isinstance(world.s.reconcile()[0], Break)


@pytest.mark.p1
@pytest.mark.invariant("INV-02", "INV-03", "INV-09")
def test_restart_many_times_mid_flow_keeps_every_invariant(tmp_path):
    s = PaymentSystem(tmp_path / "db.sqlite")
    w = World(s)
    a, b = w.account(funded=200_000), w.account()
    for i in range(10):
        w.payout(a, 1_000 + i)
        w.internal(a, b, 100)
        s.step()
        s.restart()
        w.svc = s.service
        assert_healthy(s)
    s.run_until_idle()
    assert_healthy(s, at_rest=True)
