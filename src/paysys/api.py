"""HTTP API (FastAPI). Errors are RFC 9457 problem documents; clients branch on `code`.

Endpoints:
  POST /v1/accounts                       open an account            (X-Api-Key)
  GET  /v1/accounts/{id}                  balance                    (X-Api-Key)
  GET  /v1/accounts/{id}/entries          ledger lines               (X-Api-Key)
  POST /v1/transfers                      internal 201 / payout 202  (X-Api-Key, Idempotency-Key)
  GET  /v1/transfers/{id}                 transfer                   (X-Api-Key)
  GET  /v1/transfers/{id}/view            client-facing status       (X-Api-Key)
  POST /v1/bank/callbacks                 signed bank notifications  (Bank-Signature)
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from paysys.service import ApiError
from paysys.system import PaymentSystem

AMOUNT = r"^(0|[1-9][0-9]{0,14})$"
Key = Annotated[str | None, Header(alias="X-Api-Key")]
IdemKey = Annotated[str | None, Header(alias="Idempotency-Key")]
BankSig = Annotated[str | None, Header(alias="Bank-Signature")]


class Problem(BaseModel):
    type: str = "about:blank"
    status: int
    code: str
    detail: str


class AccountIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    currency: Literal["USD"] = "USD"


class Account(BaseModel):
    id: str
    currency: str
    status: str
    balance_minor: str = Field(pattern=AMOUNT)


POSITIVE = r"^[1-9][0-9]{0,14}$"  # requests: at least 1 cent


class InternalTransferIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["internal"]
    source_account_id: str = Field(min_length=1, max_length=64)
    destination_account_id: str = Field(min_length=1, max_length=64)
    amount_minor: str = Field(pattern=POSITIVE, description="Integer cents as a string, at least 1")


class PayoutIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["payout"]
    source_account_id: str = Field(min_length=1, max_length=64)
    destination_iban: str = Field(pattern=r"^[A-Za-z0-9]{5,34}$")
    amount_minor: str = Field(pattern=POSITIVE, description="Integer cents as a string, at least 1")


TransferIn = Annotated[InternalTransferIn | PayoutIn, Field(discriminator="kind")]


class Transfer(BaseModel):
    id: str
    kind: Literal["internal", "payout", "deposit"]
    status: Literal["pending", "submitted", "settled", "failed", "returned"]
    source_account_id: str
    destination: str
    amount_minor: str = Field(pattern=AMOUNT)
    fee_minor: str = Field(pattern=AMOUNT)
    currency: str
    failure: str | None
    version: int
    created_at: str
    updated_at: str
    replayed: bool = False


class Entry(BaseModel):
    entry_id: str
    kind: str
    transfer_id: str | None
    corrects: str | None
    amount_minor: str = Field(pattern=r"^-?(0|[1-9][0-9]{0,14})$")
    created_at: str


class TransferView(BaseModel):
    transfer_id: str
    status: str | None
    version: int


ERRORS: dict[int | str, dict[str, Any]] = {401: {"model": Problem}, 404: {"model": Problem}, 409: {"model": Problem},
          422: {"model": Problem}}  # fmt: skip


def create_app(system: PaymentSystem) -> FastAPI:
    app = FastAPI(title="paysys", version="1.0.0")
    svc = system.service

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, e: ApiError) -> JSONResponse:
        return JSONResponse(Problem(status=e.status, code=e.code, detail=e.detail).model_dump(),
                            status_code=e.status, media_type="application/problem+json")  # fmt: skip

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, e: StarletteHTTPException) -> JSONResponse:
        # A body that is not valid JSON/UTF-8 is a validation error like any other: one code.
        status = 422 if e.status_code == 400 else e.status_code
        code = {401: "unauthorized", 404: "not_found", 405: "method_not_allowed"}.get(status, "validation")
        return JSONResponse(Problem(status=status, code=code, detail=str(e.detail)).model_dump(),
                            status_code=status, media_type="application/problem+json",
                            headers=getattr(e, "headers", None))  # keeps Allow on 405  # fmt: skip

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, e: RequestValidationError) -> JSONResponse:
        first = e.errors()[0] if e.errors() else {}
        detail = f"{'.'.join(str(x) for x in first.get('loc', []))}: {first.get('msg', 'invalid')}"
        return JSONResponse(Problem(status=422, code="validation", detail=detail).model_dump(),
                            status_code=422, media_type="application/problem+json")  # fmt: skip

    @app.post("/v1/accounts", status_code=201, response_model=Account, responses=ERRORS)
    def open_account(body: AccountIn, x_api_key: Key = None) -> dict:
        return svc.open_account(svc.tenant_for_key(x_api_key), body.currency)

    @app.get("/v1/accounts/{account_id}", response_model=Account, responses=ERRORS)
    def get_account(account_id: str, x_api_key: Key = None) -> dict:
        return svc.get_account(svc.tenant_for_key(x_api_key), account_id)

    @app.get("/v1/accounts/{account_id}/entries", response_model=list[Entry], responses=ERRORS)
    def entries(account_id: str, x_api_key: Key = None) -> list[dict]:
        return svc.account_entries(svc.tenant_for_key(x_api_key), account_id)

    @app.post("/v1/transfers", status_code=201, response_model=Transfer,
              responses={**ERRORS, 202: {"model": Transfer}})  # fmt: skip
    def create_transfer(
        body: TransferIn, x_api_key: Key = None, idempotency_key: IdemKey = None
    ) -> JSONResponse:
        tenant = svc.tenant_for_key(x_api_key)
        body_dict = body.model_dump(exclude_none=True)
        code, resp = svc.create_transfer(tenant, idempotency_key, body_dict)
        media = "application/problem+json" if code >= 400 else "application/json"
        return JSONResponse(resp, status_code=code, media_type=media)

    @app.get("/v1/transfers/{transfer_id}", response_model=Transfer, responses=ERRORS)
    def get_transfer(transfer_id: str, x_api_key: Key = None) -> dict:
        return svc.get_transfer(svc.tenant_for_key(x_api_key), transfer_id)

    @app.get("/v1/transfers/{transfer_id}/view", response_model=TransferView, responses=ERRORS)
    def view(transfer_id: str, x_api_key: Key = None) -> dict:
        return svc.client_view(svc.tenant_for_key(x_api_key), transfer_id)

    @app.post("/v1/bank/callbacks", responses=ERRORS)
    async def bank_callback(request: Request, bank_signature: BankSig = None) -> dict:
        return svc.handle_bank_callback(await request.body(), bank_signature)

    def openapi() -> dict:
        """Document errors as RFC 9457 application/problem+json, which is what is sent."""
        if app.openapi_schema:
            return app.openapi_schema
        from fastapi.openapi.utils import get_openapi

        spec = get_openapi(title=app.title, version=app.version, routes=app.routes)
        for ops in spec["paths"].values():
            for op in ops.values():
                for code, resp in op.get("responses", {}).items():
                    content = resp.get("content", {})
                    if code.startswith("4") and "application/json" in content:
                        content["application/problem+json"] = content.pop("application/json")
        app.openapi_schema = spec
        return spec

    app.openapi = openapi  # type: ignore[method-assign]
    return app
