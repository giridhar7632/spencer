import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.modules.transactions.models import Transaction
from app.modules.transactions.schemas import (
    AccountBalance,
    BalancesOut,
    IncomePut,
    InvestmentPut,
    RefundPut,
    TransactionFilters,
    TransactionOut,
    TransactionPage,
    TransactionPatch,
    TransactionPut,
    TransferPut,
)
from app.modules.transactions.service import TransactionService
from app.modules.users.deps import AuthenticatedUser

router = APIRouter(tags=["transactions"])
# Registered before the accounts router so /accounts/balances is not read as /accounts/{id}.
balances_router = APIRouter(prefix="/accounts", tags=["accounts"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]
_CREATED: dict[int | str, dict[str, Any]] = {201: {"model": TransactionOut}}


def _respond(result: tuple[Transaction, bool], response: Response) -> TransactionOut:
    tx, created = result
    response.status_code = 201 if created else 200
    return TransactionOut.model_validate(tx)


@balances_router.get("/balances", response_model=BalancesOut)
async def account_balances(
    user: AuthenticatedUser, session: SessionDep, as_of: Annotated[date | None, Query()] = None
) -> BalancesOut:
    """Opening balance plus every posted ledger entry on or after `opening_balance_on`
    (and on or before `as_of`, if given). Derived from the ledger; never stored."""
    rows = await TransactionService(session).balances(user, as_of)
    return BalancesOut(as_of=as_of, accounts=[AccountBalance.model_validate(r) for r in rows])


@router.get("/transactions", response_model=TransactionPage)
async def list_transactions(
    user: AuthenticatedUser, session: SessionDep, filters: Annotated[TransactionFilters, Query()]
) -> TransactionPage:
    """Newest first. Pass `next_cursor` back as `cursor` for the next page."""
    items, next_cursor = await TransactionService(session).list_page(user, filters)
    return TransactionPage(
        items=[TransactionOut.model_validate(t) for t in items], next_cursor=next_cursor
    )


@router.get("/transactions/{transaction_id}", response_model=TransactionOut)
async def get_transaction(
    transaction_id: uuid.UUID, user: AuthenticatedUser, session: SessionDep
) -> TransactionOut:
    return TransactionOut.model_validate(
        await TransactionService(session).get(user, transaction_id)
    )


@router.put("/transactions/{transaction_id}", response_model=TransactionOut, responses=_CREATED)
async def put_transaction(
    transaction_id: uuid.UUID,
    body: TransactionPut,
    response: Response,
    user: AuthenticatedUser,
    session: SessionDep,
) -> TransactionOut:
    return _respond(await TransactionService(session).put(user, transaction_id, body), response)


@router.patch("/transactions/{transaction_id}", response_model=TransactionOut)
async def patch_transaction(
    transaction_id: uuid.UUID, body: TransactionPatch, user: AuthenticatedUser, session: SessionDep
) -> TransactionOut:
    tx = await TransactionService(session).patch(user, transaction_id, body)
    return TransactionOut.model_validate(tx)


@router.delete("/transactions/{transaction_id}", status_code=204)
async def delete_transaction(
    transaction_id: uuid.UUID, user: AuthenticatedUser, session: SessionDep
) -> Response:
    await TransactionService(session).delete(user, transaction_id)
    return Response(status_code=204)


@router.put(
    "/transactions/{transaction_id}/refunds/{refund_id}",
    response_model=TransactionOut,
    responses=_CREATED,
)
async def put_refund(
    transaction_id: uuid.UUID,
    refund_id: uuid.UUID,
    body: RefundPut,
    response: Response,
    user: AuthenticatedUser,
    session: SessionDep,
) -> TransactionOut:
    """Refunds of one expense may not add up to more than the expense."""
    service = TransactionService(session)
    return _respond(await service.put_refund(user, transaction_id, refund_id, body), response)


@router.put("/transfers/{transaction_id}", response_model=TransactionOut, responses=_CREATED)
async def put_transfer(
    transaction_id: uuid.UUID,
    body: TransferPut,
    response: Response,
    user: AuthenticatedUser,
    session: SessionDep,
) -> TransactionOut:
    """Money between your own accounts (ATM withdrawal, card bill). Never counted as spending."""
    service = TransactionService(session)
    return _respond(await service.put_transfer(user, transaction_id, body), response)


@router.put("/income/{transaction_id}", response_model=TransactionOut, responses=_CREATED)
async def put_income(
    transaction_id: uuid.UUID,
    body: IncomePut,
    response: Response,
    user: AuthenticatedUser,
    session: SessionDep,
) -> TransactionOut:
    service = TransactionService(session)
    return _respond(await service.put_income(user, transaction_id, body), response)


@router.put("/investments/{transaction_id}", response_model=TransactionOut, responses=_CREATED)
async def put_investment(
    transaction_id: uuid.UUID,
    body: InvestmentPut,
    response: Response,
    user: AuthenticatedUser,
    session: SessionDep,
) -> TransactionOut:
    service = TransactionService(session)
    return _respond(await service.put_investment(user, transaction_id, body), response)


@router.post("/transactions/{transaction_id}/approve", response_model=TransactionOut)
async def approve(
    transaction_id: uuid.UUID, user: AuthenticatedUser, session: SessionDep
) -> TransactionOut:
    """A recurring occurrence waiting for approval: count it from now on."""
    return TransactionOut.model_validate(
        await TransactionService(session).decide(user, transaction_id, approve=True)
    )


@router.post("/transactions/{transaction_id}/skip", response_model=TransactionOut)
async def skip(
    transaction_id: uuid.UUID, user: AuthenticatedUser, session: SessionDep
) -> TransactionOut:
    """A recurring occurrence waiting for approval: don't count it. It is not created again."""
    return TransactionOut.model_validate(
        await TransactionService(session).decide(user, transaction_id, approve=False)
    )
