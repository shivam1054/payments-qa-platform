"""Business journeys through the public API only (src: docs/strategy.md, e2e layer).
The driver decides the target: the local reference system today, staging later."""

from __future__ import annotations

import uuid

import pytest

from paysys.bank import BankFaults

IBAN = "DE89370400440532013000"
pytestmark = [pytest.mark.invariant("INV-08", "INV-10", "INV-11")]


def _balance(driver, key, acct) -> int:
    return int(driver.get_account(key, acct).json()["balance_minor"])


@pytest.mark.p0
@pytest.mark.invariant("INV-02", "INV-03", "INV-15")
def test_fund_move_pay_out_and_reconcile(driver, client):
    key, a, b = client
    r = driver.transfer(key, {"kind": "internal", "source_account_id": a, "destination_account_id": b,
                              "amount_minor": "2500"}, str(uuid.uuid4()))  # fmt: skip
    assert r.status_code == 201 and r.json()["status"] == "settled"
    p = driver.transfer(key, {"kind": "payout", "source_account_id": a, "destination_iban": IBAN,
                              "amount_minor": "10000"}, str(uuid.uuid4()))  # fmt: skip
    assert p.status_code == 202 and p.json()["status"] == "pending"
    fee = int(p.json()["fee_minor"])
    driver.settle()
    assert driver.get_transfer(key, p.json()["id"]).json()["status"] == "settled"
    assert _balance(driver, key, a) == 100_000 - 2_500 - 10_000 - fee
    assert _balance(driver, key, b) == 2_500
    lines = driver.entries(key, a).json()
    assert sum(int(x["amount_minor"]) for x in lines) == _balance(driver, key, a), (
        "the statement adds up to the balance"
    )
    assert driver.reconciliation_breaks() == []


@pytest.mark.p0
@pytest.mark.invariant("INV-06")
@pytest.mark.failure_mode("FM-01")
def test_client_retries_after_losing_the_response(driver, client):
    key, a, _ = client
    body = {"kind": "payout", "source_account_id": a, "destination_iban": IBAN, "amount_minor": "7000"}
    idem = str(uuid.uuid4())
    first = driver.transfer(key, body, idem)
    again = driver.transfer(key, body, idem)  # the client never saw `first`
    assert (first.status_code, again.status_code) == (202, 202)
    assert first.json()["id"] == again.json()["id"]
    driver.settle()
    assert _balance(driver, key, a) == 100_000 - 7_000 - int(first.json()["fee_minor"])


@pytest.mark.p0
@pytest.mark.failure_mode("FM-11")
def test_rejected_payout_refunds_the_client(driver, client):
    key, a, _ = client
    driver.system.bank.faults = BankFaults(reject=1.0)
    p = driver.transfer(key, {"kind": "payout", "source_account_id": a, "destination_iban": IBAN,
                              "amount_minor": "30000"}, str(uuid.uuid4())).json()  # fmt: skip
    driver.settle()
    got = driver.get_transfer(key, p["id"]).json()
    assert (got["status"], got["failure"]) == ("failed", "bank_rejected")
    assert _balance(driver, key, a) == 100_000


@pytest.mark.p0
@pytest.mark.failure_mode("FM-12")
def test_returned_payout_refunds_amount_and_fee(driver, client):
    key, a, _ = client
    driver.system.bank.faults = BankFaults(return_after_settle=1.0)
    p = driver.transfer(key, {"kind": "payout", "source_account_id": a, "destination_iban": IBAN,
                              "amount_minor": "30000"}, str(uuid.uuid4())).json()  # fmt: skip
    driver.settle()
    driver.system.step()
    driver.system.step()
    assert driver.get_transfer(key, p["id"]).json()["status"] == "returned"
    assert _balance(driver, key, a) == 100_000


@pytest.mark.p1
@pytest.mark.invariant("INV-12")
def test_client_view_catches_up_with_the_truth(driver, client):
    key, a, _ = client
    p = driver.transfer(key, {"kind": "payout", "source_account_id": a, "destination_iban": IBAN,
                              "amount_minor": "100"}, str(uuid.uuid4())).json()  # fmt: skip
    driver.settle()
    v = driver.view(key, p["id"]).json()
    t = driver.get_transfer(key, p["id"]).json()
    assert (v["status"], v["version"]) == (t["status"], t["version"])


@pytest.mark.p0
@pytest.mark.invariant("INV-04")
def test_overdraft_is_refused_through_the_api(driver, client):
    key, a, _ = client
    r = driver.transfer(key, {"kind": "payout", "source_account_id": a, "destination_iban": IBAN,
                              "amount_minor": "100000"}, str(uuid.uuid4()))  # fmt: skip
    assert (r.status_code, r.json()["code"]) == (422, "insufficient_funds")
    assert r.headers["content-type"].startswith("application/problem+json")
    assert _balance(driver, key, a) == 100_000
