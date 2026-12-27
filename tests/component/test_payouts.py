"""Payout lifecycle with a controllable bank (src: docs/failure-modes.md FM-09..FM-15)."""

from __future__ import annotations

import json

import pytest

from paysys.bank import BankFaults, BankTimeout
from paysys.money import fee_for
from paysys.service import PAYOUT_FEE
from paysys.system import Faults

pytestmark = [pytest.mark.invariant("INV-10", "INV-11")]


@pytest.mark.p0
@pytest.mark.invariant("INV-04", "INV-08", "INV-15")
def test_payout_reserves_then_settles_and_charges_the_fee_once(world):
    a = world.account(funded=100_000)
    code, t = world.payout(a, 10_000)
    fee = fee_for(10_000, **PAYOUT_FEE)
    assert (code, t["status"], int(t["fee_minor"])) == (202, "pending", fee)
    assert world.balance(a) == 100_000 - 10_000 - fee, "amount + fee reserved at once"
    world.s.run_until_idle()
    assert world.status(t["id"]) == "settled"
    assert world.balance(a) == 100_000 - 10_000 - fee
    assert world.s.bank.payments[t["id"]].times_paid == 1
    world.healthy(at_rest=True)


@pytest.mark.p0
@pytest.mark.invariant("INV-04")
def test_payout_above_balance_is_refused_and_moves_nothing(world):
    a = world.account(funded=1_000)
    code, body = world.payout(a, 1_000)  # 1,000 + fee > 1,000
    assert (code, body["code"], body["transfer"]["status"]) == (422, "insufficient_funds", "failed")
    assert world.balance(a) == 1_000
    world.s.run_until_idle()
    assert world.s.bank.payments == {}
    world.healthy(at_rest=True)


@pytest.mark.p0
@pytest.mark.failure_mode("FM-11")
def test_bank_reject_releases_the_reserve_with_a_correcting_entry(faulty_world):
    w = faulty_world(Faults(bank=BankFaults(reject=1.0)))
    a = w.account(funded=50_000)
    _, t = w.payout(a, 20_000)
    w.s.run_until_idle()
    got = w.svc.get_transfer(w.tenant.id, t["id"])
    assert (got["status"], got["failure"]) == ("failed", "bank_rejected")
    assert w.balance(a) == 50_000, "amount and fee both come back"
    release = [e for e in w.svc.account_entries(w.tenant.id, a) if e["kind"] == "payout_release"]
    assert len(release) == 1 and release[0]["corrects"], "a new linked entry, not an edit"
    w.healthy(at_rest=True)


@pytest.mark.p0
@pytest.mark.failure_mode("FM-09")
@pytest.mark.invariant("INV-07")
def test_timeout_before_receipt_is_retried_and_paid_once(faulty_world):
    w = faulty_world(Faults(bank=BankFaults(timeout_before=1.0)))
    a = w.account(funded=50_000)
    _, t = w.payout(a, 10_000)
    for _ in range(5):
        w.s.step()
    assert w.status(t["id"]) == "pending", "an unknown outcome never fails the payout"
    assert w.balance(a) < 50_000, "funds stay reserved while the outcome is unknown"
    w.s.faults.bank.timeout_before = 0  # the bank recovers
    w.s.run_until_idle()
    assert w.status(t["id"]) == "settled"
    assert w.s.bank.payments[t["id"]].times_paid == 1
    w.healthy(at_rest=True)


@pytest.mark.p0
@pytest.mark.failure_mode("FM-10")
@pytest.mark.invariant("INV-07", "INV-08")
def test_timeout_after_receipt_is_not_treated_as_failure(faulty_world):
    """The bank got the request and will pay; releasing the funds here would lose the money."""
    w = faulty_world(Faults(bank=BankFaults(timeout_after=1.0)))
    a = w.account(funded=50_000)
    _, t = w.payout(a, 10_000)
    w.s.step()
    assert w.s.bank.payments[t["id"]].status == "accepted"
    assert w.status(t["id"]) == "pending"
    w.s.faults.bank.timeout_after = 0
    w.s.run_until_idle()
    assert w.status(t["id"]) == "settled"
    assert w.s.bank.payments[t["id"]].times_paid == 1
    w.healthy(at_rest=True)


@pytest.mark.p0
@pytest.mark.failure_mode("FM-12")
@pytest.mark.invariant("INV-15")
def test_bank_return_credits_amount_and_fee_back(faulty_world):
    w = faulty_world(Faults(bank=BankFaults(return_after_settle=1.0)))
    a = w.account(funded=50_000)
    _, t = w.payout(a, 10_000)
    w.s.run_until_idle()
    for _ in range(3):
        w.s.step()
    got = w.svc.get_transfer(w.tenant.id, t["id"])
    assert (got["status"], got["failure"]) == ("returned", "R01")
    assert w.balance(a) == 50_000
    w.healthy(at_rest=True)


@pytest.mark.p0
@pytest.mark.failure_mode("FM-13")
def test_duplicate_bank_callbacks_have_no_effect(faulty_world):
    w = faulty_world(Faults(bank=BankFaults(duplicate_callback=1.0)))
    a = w.account(funded=50_000)
    _, t = w.payout(a, 10_000)
    w.s.run_until_idle()
    assert {"result": "duplicate"} in w.s.callback_results
    assert w.balance(a) == 50_000 - 10_000 - int(t["fee_minor"])
    w.healthy(at_rest=True)


@pytest.mark.p0
@pytest.mark.failure_mode("FM-15")
def test_same_deposit_notified_twice_is_credited_once(world):
    a = world.account()
    world.s.bank.receive_deposit("bank-ref-1", a, 7_000)
    body = json.dumps({"callback_id": "cb_other", "type": "deposit.received", "bank_ref": "bank-ref-1",
                       "account_ref": a, "amount_minor": "7000"}).encode()  # fmt: skip
    world.s.run_until_idle()
    assert world.svc.handle_bank_callback(body, world.s.bank.sign(body)) == {"result": "duplicate"}
    assert world.balance(a) == 7_000
    world.healthy(at_rest=True)


@pytest.mark.p1
@pytest.mark.invariant("INV-02", "INV-08")
def test_deposit_for_unknown_account_is_parked_in_suspense_not_lost(world):
    world.s.bank.receive_deposit("ref-unknown", "acct_does_not_exist", 4_200)
    world.s.run_until_idle()
    assert world.s.callback_results[-1] == {"result": "suspense"}
    world.healthy(at_rest=True)


@pytest.mark.p1
@pytest.mark.invariant("INV-08")
def test_callback_with_a_different_amount_is_not_booked(world):
    a = world.account(funded=50_000)
    _, t = world.payout(a, 10_000)
    world.s.step()
    body = json.dumps({"callback_id": "cb_x", "type": "payment.settled", "payment_id": t["id"],
                       "amount_minor": "10001"}).encode()  # fmt: skip
    assert world.svc.handle_bank_callback(body, world.s.bank.sign(body)) == {"result": "amount_mismatch"}
    assert world.status(t["id"]) == "submitted"
    world.healthy()


@pytest.mark.p1
def test_bank_never_accepts_non_integer_amounts():
    from paysys.bank import Bank

    with pytest.raises(ValueError, match="integer cents"):
        Bank(b"s").submit("p", 10.5, "x")  # type: ignore[arg-type]
    assert BankTimeout.__doc__ and "Never treat it as a failure" in BankTimeout.__doc__


@pytest.mark.p0
@pytest.mark.invariant("INV-08", "INV-12")
def test_settle_callback_for_a_payout_we_already_failed_is_ignored_and_flagged(faulty_world):
    """The bank claims it paid a payout we released (rejected). Never re-book it silently:
    ignore the callback, keep the ledger untouched, and let reconciliation raise the break."""
    w = faulty_world(Faults(bank=BankFaults(reject=1.0)))
    a = w.account(funded=50_000)
    _, t = w.payout(a, 10_000)
    w.s.run_until_idle()
    assert w.status(t["id"]) == "failed"
    entries = w.s.store.read().execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    w.s.bank.payments[t["id"]].status, w.s.bank.payments[t["id"]].times_paid = "settled", 1
    body = json.dumps({"callback_id": "cb_late", "type": "payment.settled", "payment_id": t["id"],
                       "amount_minor": "10000"}).encode()  # fmt: skip
    assert w.svc.handle_bank_callback(body, w.s.bank.sign(body)) == {"result": "ignored"}
    assert w.status(t["id"]) == "failed"
    assert w.s.store.read().execute("SELECT COUNT(*) FROM entries").fetchone()[0] == entries
    assert {b.kind for b in w.s.reconcile()} >= {"paid_but_not_settled", "external_balance"}
