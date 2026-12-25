import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.modules.accounts.schemas import (
    AccountOut,
    AccountPatch,
    AccountPut,
    PaymentDefaultOut,
    PaymentDefaultsOut,
    PaymentDefaultsPut,
)
from app.modules.accounts.service import AccountService
from app.modules.users.deps import AuthenticatedUser

router = APIRouter(prefix="/accounts", tags=["accounts"])
settings_router = APIRouter(prefix="/settings", tags=["settings"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]


@router.get("", response_model=list[AccountOut])
async def list_accounts(
    user: AuthenticatedUser, session: SessionDep, include_archived: Annotated[bool, Query()] = False
) -> list[AccountOut]:
    accounts = await AccountService(session).list_all(user, include_archived=include_archived)
    return [AccountOut.model_validate(a) for a in accounts]


@router.get("/{account_id}", response_model=AccountOut)
async def get_account(
    account_id: uuid.UUID, user: AuthenticatedUser, session: SessionDep
) -> AccountOut:
    return AccountOut.model_validate(await AccountService(session).get(user, account_id))


@router.put("/{account_id}", response_model=AccountOut, responses={201: {"model": AccountOut}})
async def put_account(
    account_id: uuid.UUID,
    body: AccountPut,
    response: Response,
    user: AuthenticatedUser,
    session: SessionDep,
) -> AccountOut:
    """Create or replace. The client chooses the id, so retries are safe."""
    account, created = await AccountService(session).put(user, account_id, body)
    response.status_code = 201 if created else 200
    return AccountOut.model_validate(account)


@router.patch("/{account_id}", response_model=AccountOut)
async def patch_account(
    account_id: uuid.UUID, body: AccountPatch, user: AuthenticatedUser, session: SessionDep
) -> AccountOut:
    return AccountOut.model_validate(await AccountService(session).patch(user, account_id, body))


@router.post("/{account_id}/archive", response_model=AccountOut)
async def archive_account(
    account_id: uuid.UUID, user: AuthenticatedUser, session: SessionDep
) -> AccountOut:
    return AccountOut.model_validate(await AccountService(session).archive(user, account_id))


@settings_router.get("/payment-defaults", response_model=PaymentDefaultsOut)
async def get_payment_defaults(user: AuthenticatedUser, session: SessionDep) -> PaymentDefaultsOut:
    rows = await AccountService(session).list_defaults(user)
    return PaymentDefaultsOut(defaults=[PaymentDefaultOut.model_validate(r) for r in rows])


@settings_router.put("/payment-defaults", response_model=PaymentDefaultsOut)
async def put_payment_defaults(
    body: PaymentDefaultsPut, user: AuthenticatedUser, session: SessionDep
) -> PaymentDefaultsOut:
    rows = await AccountService(session).put_defaults(user, body)
    return PaymentDefaultsOut(defaults=[PaymentDefaultOut.model_validate(r) for r in rows])
