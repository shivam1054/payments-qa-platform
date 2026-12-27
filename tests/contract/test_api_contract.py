"""The API matches its committed contract, and contract changes are reviewed
(src: contracts/openapi.json)."""

from __future__ import annotations

import copy
import json

import pytest

from qa.contracts import SNAPSHOT, breaking_changes, current_openapi


@pytest.mark.p0
def test_app_matches_the_committed_openapi_snapshot():
    """Any API change must update contracts/openapi.json in the same change, so it is reviewed."""
    new, old = current_openapi(), json.loads(SNAPSHOT.read_text())
    assert not breaking_changes(old, new), breaking_changes(old, new)
    assert new == old, "API changed: run scripts/update_contracts.py and review the diff"


@pytest.mark.p0
@pytest.mark.invariant("INV-05")
def test_every_money_field_in_the_contract_is_a_digit_string():
    schemas = current_openapi()["components"]["schemas"]
    money = [(n, p, s) for n, sch in schemas.items() for p, s in sch.get("properties", {}).items()
             if p.endswith("_minor")]  # fmt: skip
    assert money
    for name, prop, spec in money:
        assert spec.get("type") == "string" and "pattern" in spec, f"{name}.{prop} must be a digit string"


@pytest.mark.p1
@pytest.mark.parametrize("mutate, expect", [
    (lambda s: s["paths"].pop("/v1/transfers"), "operation removed"),
    (lambda s: s["components"]["schemas"]["Transfer"]["properties"].pop("fee_minor"), "removed"),
    (lambda s: s["components"]["schemas"]["PayoutIn"]["required"].append("memo"), "newly required"),
    (lambda s: s["components"]["schemas"]["Transfer"]["properties"]["status"].__setitem__("enum", ["pending"]), "enum narrowed"),
])  # fmt: skip
def test_breaking_change_detector_catches_each_kind(mutate, expect):
    old = current_openapi()
    new = copy.deepcopy(old)
    mutate(new)
    assert any(expect in b for b in breaking_changes(old, new)), breaking_changes(old, new)
