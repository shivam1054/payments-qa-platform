"""Auth, tenant isolation, signed callbacks, money-field abuse (src: docs/failure-modes.md
FM-14, FM-17, FM-18)."""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient

from paysys.api import create_app
from paysys.system import PaymentSystem
from qa.invariants import assert_healthy

IBAN = "DE89370400440532013000"


@pytest.fixture
def env(tmp_path):
    s = PaymentSystem(tmp_path / "db.sqlite")
    http = TestClient(create_app(s))
    keys = [s.service.create_tenant().api_key for _ in range(2)]
    accts = [http.post("/v1/accounts", json={}, headers={"X-Api-Key": k}).json()["id"] for k in keys]
    s.bank.receive_deposit("sec-1", accts[0], 50_000)
    s.bank.receive_deposit("sec-2", accts[1], 50_000)
    s.run_until_idle()
    yield s, http, keys, accts
    assert_healthy(s, at_rest=False)


def _h(key, idem=True):
    h = {"X-Api-Key": key}
    if idem:
        h["Idempotency-Key"] = str(uuid.uuid4())
    return h


@pytest.mark.p0
@pytest.mark.parametrize("key", [None, "", "key_wrong", "' OR 1=1 --"])
def test_every_endpoint_needs_a_valid_key(env, key):
    _, http, _, accts = env
    h = {} if key is None else {"X-Api-Key": key}
    for method, path, body in [("post", "/v1/accounts", {}), ("get", f"/v1/accounts/{accts[0]}", None),
                               ("get", f"/v1/accounts/{accts[0]}/entries", None),
                               ("post", "/v1/transfers", {"kind": "internal", "source_account_id": accts[0],
                                                          "destination_account_id": accts[0], "amount_minor": "1"}),
                               ("get", "/v1/transfers/xfer_1", None)]:  # fmt: skip
        r = getattr(http, method)(
            path, headers={**h, "Idempotency-Key": "x"}, **({"json": body} if body is not None else {})
        )
        assert (r.status_code, r.json()["code"]) == (401, "unauthorized"), (method, path)


@pytest.mark.p0
@pytest.mark.invariant("INV-14")
@pytest.mark.failure_mode("FM-18")
def test_another_clients_money_is_invisible_and_untouchable(env):
    s, http, (k1, k2), (a1, a2) = env
    p = http.post("/v1/transfers", headers=_h(k2), json={"kind": "payout", "source_account_id": a2,
                                                         "destination_iban": IBAN, "amount_minor": "100"}).json()  # fmt: skip
    for path in (f"/v1/accounts/{a2}", f"/v1/accounts/{a2}/entries", f"/v1/transfers/{p['id']}",
                 f"/v1/transfers/{p['id']}/view"):  # fmt: skip
        r = http.get(path, headers=_h(k1, idem=False))
        assert r.status_code == 404, path  # 404, not 403: existence is not leaked
    steal = http.post("/v1/transfers", headers=_h(k1), json={"kind": "internal", "source_account_id": a2,
                                                             "destination_account_id": a1, "amount_minor": "100"})  # fmt: skip
    push = http.post("/v1/transfers", headers=_h(k1), json={"kind": "internal", "source_account_id": a1,
                                                            "destination_account_id": a2, "amount_minor": "100"})  # fmt: skip
    payout = http.post("/v1/transfers", headers=_h(k1), json={"kind": "payout", "source_account_id": a2,
                                                              "destination_iban": IBAN, "amount_minor": "100"})  # fmt: skip
    assert (steal.status_code, push.status_code, payout.status_code) == (404, 404, 404)
    assert http.get(f"/v1/accounts/{a1}", headers=_h(k1, False)).json()["balance_minor"] == "50000"


@pytest.mark.p0
@pytest.mark.failure_mode("FM-14")
def test_forged_or_tampered_bank_callbacks_move_nothing(env):
    s, http, (k1, _), (a1, _) = env
    body = json.dumps({"callback_id": "cb_evil", "type": "deposit.received", "bank_ref": "evil",
                       "account_ref": a1, "amount_minor": "999999"}).encode()  # fmt: skip
    good_sig = s.bank.sign(body)
    tampered = body.replace(b"999999", b"999998")
    for content, sig in [(body, None), (body, "deadbeef"), (tampered, good_sig), (body, good_sig.upper())]:
        h = {"Content-Type": "application/json"}
        if sig is not None:
            h["Bank-Signature"] = sig
        r = http.post("/v1/bank/callbacks", content=content, headers=h)
        assert (r.status_code, r.json()["code"]) == (401, "bad_signature")
    assert http.get(f"/v1/accounts/{a1}", headers=_h(k1, False)).json()["balance_minor"] == "50000"


@pytest.mark.p0
@pytest.mark.invariant("INV-05")
@pytest.mark.failure_mode("FM-17")
@pytest.mark.parametrize("amount", ["0", "-100", "1.5", "1e3", "١٠٠", " 100", "100 ", "0100",
                                    "9999999999999999", 100, 1.5, None, True, [], {}])  # fmt: skip
def test_malformed_money_is_refused_and_nothing_moves(env, amount):
    s, http, (k1, _), (a1, _) = env
    before = s.store.read().execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    r = http.post("/v1/transfers", headers=_h(k1), json={"kind": "payout", "source_account_id": a1,
                                                         "destination_iban": IBAN, "amount_minor": amount})  # fmt: skip
    assert (r.status_code, r.json()["code"]) == (422, "validation")
    assert s.store.read().execute("SELECT COUNT(*) FROM entries").fetchone()[0] == before


@pytest.mark.p1
@pytest.mark.parametrize("extra", [{"fee_minor": "0"}, {"status": "settled"}, {"tenant_id": "ten_x"}])
def test_clients_cannot_set_server_owned_fields(env, extra):
    _, http, (k1, _), (a1, _) = env
    r = http.post("/v1/transfers", headers=_h(k1), json={"kind": "payout", "source_account_id": a1,
                                                         "destination_iban": IBAN, "amount_minor": "100", **extra})  # fmt: skip
    assert r.status_code == 422


@pytest.mark.p1
def test_injection_strings_in_ids_are_just_unknown_ids(env):
    s, http, (k1, _), _ = env
    for evil in ("1' OR '1'='1", "acct_1; DROP TABLE postings", "../../etc/passwd"):
        assert http.get(f"/v1/accounts/{evil}", headers=_h(k1, False)).status_code == 404
    assert s.store.read().execute("SELECT COUNT(*) FROM postings").fetchone()[0] > 0
