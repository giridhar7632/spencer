import uuid

from sqlalchemy import select

from app.modules.accounts.models import Account, PaymentMethodDefault
from app.shared.base_repository import BaseRepository


class AccountRepository(BaseRepository[Account]):
    model = Account
    has_unique_name = True

    async def list_all(self, user_id: uuid.UUID, *, include_archived: bool) -> list[Account]:
        stmt = select(Account).where(Account.user_id == user_id, Account.deleted_at.is_(None))
        if not include_archived:
            stmt = stmt.where(Account.is_archived.is_(False))
        result = await self.session.execute(stmt.order_by(Account.sort_order, Account.name))
        return list(result.scalars())


class PaymentDefaultRepository(BaseRepository[PaymentMethodDefault]):
    model = PaymentMethodDefault

    async def list_all(self, user_id: uuid.UUID) -> list[PaymentMethodDefault]:
        result = await self.session.execute(
            select(PaymentMethodDefault)
            .where(
                PaymentMethodDefault.user_id == user_id, PaymentMethodDefault.deleted_at.is_(None)
            )
            .order_by(PaymentMethodDefault.payment_method)
        )
        return list(result.scalars())

    async def get_by_method(
        self, user_id: uuid.UUID, payment_method: str, *, lock: bool = True
    ) -> PaymentMethodDefault | None:
        stmt = select(PaymentMethodDefault).where(
            PaymentMethodDefault.user_id == user_id,
            PaymentMethodDefault.payment_method == payment_method,
        )
        if lock:
            stmt = stmt.with_for_update()
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def methods_using(self, user_id: uuid.UUID, account_id: uuid.UUID) -> list[str]:
        result = await self.session.execute(
            select(PaymentMethodDefault.payment_method).where(
                PaymentMethodDefault.user_id == user_id,
                PaymentMethodDefault.account_id == account_id,
                PaymentMethodDefault.deleted_at.is_(None),
            )
        )
        return list(result.scalars())
