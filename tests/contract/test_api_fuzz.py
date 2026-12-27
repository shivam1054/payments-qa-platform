"""Schemathesis: every operation fuzzed from the schema, single calls and stateful chains
(create account -> read it -> transfer -> read transfer -> view). Every response must match
the contract, none may be a 5xx, and no fuzzed input may break a money invariant."""

from __future__ import annotations

import uuid

import pytest
import schemathesis
from hypothesis import HealthCheck, settings
from schemathesis.specs.openapi.checks import positive_data_acceptance

from paysys.api import create_app
from paysys.system import PaymentSystem
from qa.invariants import assert_healthy

SYSTEM = PaymentSystem()
TENANT = SYSTEM.service.create_tenant()
_seed = SYSTEM.service.open_account(TENANT.id)
SYSTEM.bank.receive_deposit("fuzz-funds", _seed["id"], 10_000_000)
SYSTEM.run_until_idle()
APP = create_app(SYSTEM)
schema = schemathesis.openapi.from_asgi("/openapi.json", APP)
pytestmark = [pytest.mark.invariant("INV-05", "INV-14")]


def _headers() -> dict:
    return {"X-Api-Key": TENANT.api_key, "Idempotency-Key": str(uuid.uuid4())}


@pytest.mark.p1
@pytest.mark.failure_mode("FM-17")
@schema.parametrize()
@settings(max_examples=30, deadline=None, suppress_health_check=list(HealthCheck))
def test_every_operation_conforms_and_never_errors(case):
    headers = _headers()
    excluded = []
    if case.path == "/v1/bank/callbacks":
        headers["Bank-Signature"] = "forged"  # fuzzed callbacks are never signed: always 401
    if case.path == "/v1/transfers" and case.method == "POST":
        # A schema-valid transfer can still be refused for business reasons (not enough money,
        # same account): 422 with a business code. The check below replaces the generic one.
        excluded.append(positive_data_acceptance)
    r = case.call_and_validate(headers=headers, excluded_checks=excluded)
    if case.path == "/v1/transfers" and r.status_code == 422 and case.method == "POST":
        assert r.json()["code"] in {"validation", "insufficient_funds", "idempotency_key_reused"}
    if case.path == "/v1/bank/callbacks" and case.method == "POST":
        assert r.status_code in (401, 422), "unsigned callbacks are always refused"
    assert_healthy(SYSTEM)


class APIWorkflow(schema.as_state_machine()):
    def get_call_kwargs(self, case):
        return {"headers": _headers()}

    def teardown(self):
        assert_healthy(SYSTEM)


TestStatefulAPI = APIWorkflow.TestCase
TestStatefulAPI.settings = settings(max_examples=25, stateful_step_count=8, deadline=None,
                                    suppress_health_check=list(HealthCheck))  # fmt: skip
pytest.mark.p1(TestStatefulAPI)
