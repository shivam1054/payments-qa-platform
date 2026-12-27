"""Drivers: how end-to-end tests reach the system. Tests use only this interface.

`LocalDriver` runs the reference system in-process behind its real HTTP API (FastAPI test
client) and routes bank callbacks through the HTTP endpoint too. To test a real platform,
write a `StagingDriver` with the same methods (HTTP to staging, the bank sandbox's deposit
simulator, polling instead of `settle()`), select it with `PAYSYS_TARGET=staging`, and keep
every e2e test unchanged.
"""

from __future__ import annotations

import os
from typing import Protocol

from fastapi.testclient import TestClient

from paysys.api import create_app
from paysys.system import PaymentSystem


class Response(Protocol):
    status_code: int

    def json(self) -> dict: ...


class PaymentsDriver(Protocol):
    def new_client(self) -> str: ...
    def open_account(self, api_key: str) -> Response: ...
    def get_account(self, api_key: str, account_id: str) -> Response: ...
    def entries(self, api_key: str, account_id: str) -> Response: ...
    def transfer(self, api_key: str, body: dict, idem_key: str | None) -> Response: ...
    def get_transfer(self, api_key: str, transfer_id: str) -> Response: ...
    def view(self, api_key: str, transfer_id: str) -> Response: ...
    def deposit(self, account_id: str, amount_minor: int, bank_ref: str) -> None: ...
    def settle(self) -> None: ...
    def reconciliation_breaks(self) -> list: ...


class LocalDriver:
    def __init__(self, system: PaymentSystem | None = None):
        self.system = system or PaymentSystem()
        self.http = TestClient(create_app(self.system))
        self.system.deliver_callback = self._post_callback

    def _post_callback(self, body: bytes, sig: str) -> dict:
        r = self.http.post("/v1/bank/callbacks", content=body,
                           headers={"Bank-Signature": sig, "Content-Type": "application/json"})  # fmt: skip
        assert r.status_code == 200, r.text
        return r.json()

    def new_client(self) -> str:
        return self.system.service.create_tenant().api_key

    def open_account(self, api_key: str) -> Response:
        return self.http.post("/v1/accounts", json={}, headers={"X-Api-Key": api_key})

    def get_account(self, api_key: str, account_id: str) -> Response:
        return self.http.get(f"/v1/accounts/{account_id}", headers={"X-Api-Key": api_key})

    def entries(self, api_key: str, account_id: str) -> Response:
        return self.http.get(f"/v1/accounts/{account_id}/entries", headers={"X-Api-Key": api_key})

    def transfer(self, api_key: str, body: dict, idem_key: str | None) -> Response:
        headers = {"X-Api-Key": api_key}
        if idem_key is not None:
            headers["Idempotency-Key"] = idem_key
        return self.http.post("/v1/transfers", json=body, headers=headers)

    def get_transfer(self, api_key: str, transfer_id: str) -> Response:
        return self.http.get(f"/v1/transfers/{transfer_id}", headers={"X-Api-Key": api_key})

    def view(self, api_key: str, transfer_id: str) -> Response:
        return self.http.get(f"/v1/transfers/{transfer_id}/view", headers={"X-Api-Key": api_key})

    def deposit(self, account_id: str, amount_minor: int, bank_ref: str) -> None:
        self.system.bank.receive_deposit(bank_ref, account_id, amount_minor)

    def settle(self) -> None:
        self.system.run_until_idle()

    def reconciliation_breaks(self) -> list:
        return self.system.reconcile()


def make_driver() -> LocalDriver:
    target = os.environ.get("PAYSYS_TARGET", "local")
    if target != "local":
        raise NotImplementedError(f"PAYSYS_TARGET={target}: add a driver in src/qa/drivers.py")
    return LocalDriver()
