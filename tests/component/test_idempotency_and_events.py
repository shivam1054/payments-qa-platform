"""Idempotency (INV-06) and event handling (INV-12, INV-13) in the service."""

from __future__ import annotations

import pytest

from paysys.service import ApiError
from tests.conftest import IBAN


@pytest.mark.p0
@pytest.mark.invariant("INV-06")
@pytest.mark.failure_mode("FM-01")
def test_retry_with_same_key_replays_and_moves_money_once(world):
    a, b = world.account(funded=10_000), world.account()
    first = world.internal(a, b, 1_000, idem="retry-1")
    again = world.internal(a, b, 1_000, idem="retry-1")
    assert again[0] == first[0] == 201
    assert again[1]["id"] == first[1]["id"] and again[1]["replayed"] is True
    assert (world.balance(a), world.balance(b)) == (9_000, 1_000)
    world.healthy()


@pytest.mark.p0
@pytest.mark.invariant("INV-06")
@pytest.mark.failure_mode("FM-01")
def test_refused_payout_is_replayed_as_refused_even_after_funding(world):
    a = world.account()
    first = world.payout(a, 5_000, idem="poor-1")
    world.s.bank.receive_deposit("fund-later", a, 100_000)
    world.s.run_until_idle()
    again = world.payout(a, 5_000, idem="poor-1")
    assert (first[0], again[0]) == (422, 422)
    assert world.balance(a) == 100_000
    world.healthy(at_rest=True)


@pytest.mark.p0
@pytest.mark.invariant("INV-06")
@pytest.mark.failure_mode("FM-03")
def test_same_key_different_body_is_refused(world):
    a, b = world.account(funded=10_000), world.account()
    world.internal(a, b, 1_000, idem="k")
    with pytest.raises(ApiError) as e:
        world.internal(a, b, 2_000, idem="k")
    assert e.value.code == "idempotency_key_reused"
    assert world.balance(b) == 1_000


@pytest.mark.p1
@pytest.mark.invariant("INV-06", "INV-14")
def test_idempotency_keys_are_scoped_per_client(system):
    from tests.conftest import World

    w1, w2 = World(system), World(system)
    a1, a2 = w1.account(funded=5_000), w2.account(funded=5_000)
    c1 = w1.payout(a1, 100, idem="shared")
    c2 = w2.payout(a2, 100, idem="shared")
    assert c1[1]["id"] != c2[1]["id"], "another client's key never replays your transfer"


@pytest.mark.p1
@pytest.mark.parametrize("key", [None, "", "x" * 256, "ключ"])
def test_idempotency_key_is_required_and_bounded(world, key):
    a, b = world.account(funded=1_000), world.account()
    with pytest.raises(ApiError) as e:
        world.svc.create_transfer(world.tenant.id, key, {"kind": "internal", "source_account_id": a,
                                                         "destination_account_id": b, "amount_minor": "1"})  # fmt: skip
    assert e.value.status == 422


@pytest.mark.p0
@pytest.mark.invariant("INV-12")
@pytest.mark.failure_mode("FM-07")
def test_client_view_ignores_older_events_delivered_late(world):
    a = world.account(funded=50_000)
    _, t = world.payout(a, 1_000)
    world.s.run_until_idle()
    events = [e for e in world.s.broker.topics["transfers"] if e["transfer_id"] == t["id"]]
    assert [e["status"] for e in events] == ["pending", "submitted", "settled"]
    world.svc.project_view(events[0])  # the oldest event arrives again, late
    assert world.svc.client_view(world.tenant.id, t["id"]) == {
        "transfer_id": t["id"],
        "status": "settled",
        "version": 3,
    }


@pytest.mark.p0
@pytest.mark.invariant("INV-13")
def test_each_state_change_writes_exactly_one_outbox_event(world):
    a, b = world.account(funded=50_000), world.account()
    world.internal(a, b, 100)
    world.payout(a, 1_000)
    world.s.run_until_idle()
    world.healthy(at_rest=True)  # INV-13 is part of the oracle


@pytest.mark.p1
def test_payout_validation(world):
    a = world.account(funded=1_000)
    for body in ({"kind": "payout", "source_account_id": a, "amount_minor": "1", "destination_iban": "x"},
                 {"kind": "refund", "source_account_id": a, "amount_minor": "1"},
                 {"kind": "payout", "source_account_id": a, "amount_minor": "1.5", "destination_iban": IBAN}):  # fmt: skip
        with pytest.raises(ApiError) as e:
            world.svc.create_transfer(world.tenant.id, "v-" + str(body), body)
        assert e.value.status == 422
