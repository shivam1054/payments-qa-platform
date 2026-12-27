"""Event contracts: what the producer publishes matches the versioned schema, and consumers
accept anything the schema allows, including fields added later (src: contracts/events)."""

from __future__ import annotations

import jsonschema
import pytest

from qa.contracts import event_schema
from tests.conftest import World

SCHEMA = event_schema("transfer.status_changed", 1)
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA, format_checker=jsonschema.FormatChecker())


@pytest.mark.p0
@pytest.mark.invariant("INV-05", "INV-13")
def test_producer_every_published_event_matches_v1(system):
    w = World(system)
    a, b = w.account(funded=100_000), w.account()
    w.internal(a, b, 500)
    w.payout(a, 2_000)
    w.payout(a, 10**9)  # refused, still an event
    system.run_until_idle()
    events = system.broker.topics["transfers"]
    assert {e["kind"] for e in events} == {"deposit", "internal", "payout"}
    for e in events:
        errors = [x.message for x in VALIDATOR.iter_errors(e)]
        assert not errors, (e, errors)


@pytest.mark.p0
def test_schema_examples_are_valid():
    for ex in SCHEMA["examples"]:
        VALIDATOR.validate(ex)


@pytest.mark.p0
@pytest.mark.invariant("INV-12")
def test_consumer_accepts_additive_fields_and_applies_by_version(world):
    """A producer may add optional fields within v1; the view consumer must keep working."""
    a = world.account(funded=10_000)
    _, t = world.payout(a, 1_000)
    world.s.run_until_idle()
    ex = {**SCHEMA["examples"][0], "transfer_id": t["id"], "version": 99, "status": "settled",
          "new_optional_field": {"anything": True}}  # fmt: skip
    VALIDATOR.validate(ex)
    world.svc.project_view(ex)
    assert world.svc.client_view(world.tenant.id, t["id"])["version"] == 99


@pytest.mark.p1
def test_schema_is_open_for_additive_change_and_strict_on_money():
    assert SCHEMA["additionalProperties"] is True
    assert SCHEMA["properties"]["amount_minor"]["type"] == "string"
    bad = {**SCHEMA["examples"][0], "amount_minor": 100}
    assert list(VALIDATOR.iter_errors(bad)), "a numeric amount must fail the contract"
