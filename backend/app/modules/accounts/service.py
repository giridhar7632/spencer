import uuid
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.db import user_transaction
from app.core.errors import ConflictError, DuplicateNameError, NotFoundError, UnprocessableError
from app.core.ids import uuid7
from app.modules.accounts.domain import methods_broken_by_type, type_allowed_for_method
from app.modules.accounts.models import Account, PaymentMethodDefault
from app.modules.accounts.repository import AccountRepository, PaymentDefaultRepository
from app.modules.accounts.schemas import AccountPatch, AccountPut, PaymentDefaultsPut
from app.modules.users.service import CurrentUser


class AccountNotFoundError(UnprocessableError):
    code = "ACCOUNT_NOT_FOUND"
    title = "Account does not exist"


class AccountArchivedError(UnprocessableError):
    code = "ACCOUNT_ARCHIVED"
    title = "Account is archived"


class PaymentDefaultTypeMismatchError(UnprocessableError):
    code = "PAYMENT_DEFAULT_TYPE_MISMATCH"
    title = "Account type does not suit this payment method"


class PaymentDefaultMethodImmutableError(ConflictError):
    code = "PAYMENT_DEFAULT_METHOD_IMMUTABLE"
    title = "A payment-method default cannot change its method"


class AccountIsPaymentDefaultError(ConflictError):
    code = "ACCOUNT_IS_PAYMENT_DEFAULT"
    title = "Account is the default for a payment method"


class AccountTypeInUseError(ConflictError):
    code = "ACCOUNT_TYPE_IN_USE"
    title = "Changing the type would break a payment-method default"


class AccountService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._accounts = AccountRepository(session)
        self._defaults = PaymentDefaultRepository(session)

    # ---- accounts ------------------------------------------------------------------------

    async def list_all(self, user: CurrentUser, *, include_archived: bool = False) -> list[Account]:
        async with user_transaction(self._session, user.id):
            return await self._accounts.list_all(user.id, include_archived=include_archived)

    async def get(self, user: CurrentUser, account_id: uuid.UUID) -> Account:
        async with user_transaction(self._session, user.id):
            return await self._require(user.id, account_id)

    async def put(
        self, user: CurrentUser, account_id: uuid.UUID, body: AccountPut
    ) -> tuple[Account, bool]:
        """Idempotent create-or-replace. Returns (account, created)."""
        async with user_transaction(self._session, user.id):
            return await self.upsert_in_transaction(user.id, account_id, body)

    # ---- sync (called inside the caller's transaction) ------------------------------------

    async def upsert_in_transaction(
        self,
        user_id: uuid.UUID,
        account_id: uuid.UUID,
        body: AccountPut,
        client_updated_at: datetime | None = None,
    ) -> tuple[Account, bool]:
        """Create or replace; a deleted id is restored. Same rules as PUT."""
        values = body.model_dump()
        existing = await self._accounts.get(user_id, account_id, include_deleted=True, lock=True)
        if existing is None:
            account = Account(id=account_id, **values)
            saved = await self._accounts.save(
                user_id, account, is_new=True, client_updated_at=client_updated_at
            )
            return saved, True
        await self._check_change(user_id, existing, values["type"], values["is_archived"])
        restored = existing.deleted_at is not None
        changed = self._accounts.apply_changes(existing, values)
        if not (changed or restored):
            return existing, False  # idempotent replay
        existing.deleted_at = None  # a PUT for a deleted id restores it
        saved = await self._accounts.save(
            user_id, existing, is_new=False, client_updated_at=client_updated_at
        )
        return saved, False

    async def delete_in_transaction(
        self, user_id: uuid.UUID, account_id: uuid.UUID, client_updated_at: datetime | None = None
    ) -> Account | None:
        """Tombstone. Refused while the account is a payment-method default."""
        account = await self._accounts.get(user_id, account_id, lock=True)
        if account is None:
            return None
        methods = await self._defaults.methods_using(user_id, account.id)
        if methods:
            raise AccountIsPaymentDefaultError(
                "Choose another default account before deleting this one", methods=methods
            )
        account.deleted_at = utcnow()
        return await self._accounts.save(
            user_id, account, is_new=False, client_updated_at=client_updated_at
        )

    async def get_for_sync(self, user_id: uuid.UUID, account_id: uuid.UUID) -> Account | None:
        """The current row (tombstones included), locked until the transaction ends."""
        return await self._accounts.get(user_id, account_id, include_deleted=True, lock=True)

    async def changes_since(self, user_id: uuid.UUID, cursor: int, limit: int) -> list[Account]:
        return await self._accounts.changes_since(user_id, cursor, limit)

    async def upsert_default_in_transaction(
        self,
        user_id: uuid.UUID,
        default_id: uuid.UUID,
        payment_method: str,
        account_id: uuid.UUID,
        client_updated_at: datetime | None = None,
    ) -> tuple[PaymentMethodDefault, bool]:
        """One payment-method default by id. A method already defaulted under another id is a
        DUPLICATE_NAME with that id, so an offline client can remap to the server's row."""
        account = await self.ensure_usable(user_id, account_id)
        if not type_allowed_for_method(payment_method, account.type):
            raise PaymentDefaultTypeMismatchError(
                f"{payment_method} cannot default to a {account.type} account"
            )
        current = await self._defaults.get_by_method(user_id, payment_method)
        if current is not None and current.id != default_id:
            raise DuplicateNameError(existing_id=str(current.id))
        row = current or await self._defaults.get(
            user_id, default_id, include_deleted=True, lock=True
        )
        if row is None:
            row = PaymentMethodDefault(
                id=default_id, payment_method=payment_method, account_id=account_id
            )
            saved = await self._defaults.save(
                user_id, row, is_new=True, client_updated_at=client_updated_at
            )
            return saved, True
        if row.payment_method != payment_method:
            raise PaymentDefaultMethodImmutableError()
        if row.account_id == account_id and row.deleted_at is None:
            return row, False
        row.account_id = account_id
        row.deleted_at = None
        saved = await self._defaults.save(
            user_id, row, is_new=False, client_updated_at=client_updated_at
        )
        return saved, False

    async def delete_default_in_transaction(
        self, user_id: uuid.UUID, default_id: uuid.UUID, client_updated_at: datetime | None = None
    ) -> PaymentMethodDefault | None:
        row = await self._defaults.get(user_id, default_id, lock=True)
        if row is None:
            return None
        row.deleted_at = utcnow()
        return await self._defaults.save(
            user_id, row, is_new=False, client_updated_at=client_updated_at
        )

    async def get_default_for_sync(
        self, user_id: uuid.UUID, default_id: uuid.UUID
    ) -> PaymentMethodDefault | None:
        return await self._defaults.get(user_id, default_id, include_deleted=True, lock=True)

    async def default_changes_since(
        self, user_id: uuid.UUID, cursor: int, limit: int
    ) -> list[PaymentMethodDefault]:
        return await self._defaults.changes_since(user_id, cursor, limit)

    async def patch(self, user: CurrentUser, account_id: uuid.UUID, body: AccountPatch) -> Account:
        changes = {name: getattr(body, name) for name in body.model_fields_set}
        async with user_transaction(self._session, user.id):
            account = await self._require(user.id, account_id, lock=True)
            if not changes:
                return account
            await self._check_change(
                user.id,
                account,
                changes.get("type", account.type),
                changes.get("is_archived", account.is_archived),
            )
            if not self._accounts.apply_changes(account, changes):
                return account
            return await self._accounts.save(user.id, account, is_new=False)

    async def archive(self, user: CurrentUser, account_id: uuid.UUID) -> Account:
        async with user_transaction(self._session, user.id):
            account = await self._require(user.id, account_id, lock=True)
            if account.is_archived:
                return account
            await self._check_change(user.id, account, account.type, True)
            account.is_archived = True
            return await self._accounts.save(user.id, account, is_new=False)

    async def ensure_exists(self, user_id: uuid.UUID, account_id: uuid.UUID) -> Account:
        """For other modules (inside their transaction): the account exists, archived or not.

        Use for references a record already had (editing an old expense on an archived card).
        """
        account = await self._accounts.get(user_id, account_id)
        if account is None:
            raise AccountNotFoundError()
        return account

    async def ensure_usable(self, user_id: uuid.UUID, account_id: uuid.UUID) -> Account:
        """For other modules: the account exists, is the user's, and is not archived.

        Must be called inside the caller's `user_transaction` (it does not open one).
        """
        account = await self._accounts.get(user_id, account_id)
        if account is None:
            raise AccountNotFoundError()
        if account.is_archived:
            raise AccountArchivedError()
        return account

    async def default_account_id(self, user_id: uuid.UUID, payment_method: str) -> uuid.UUID | None:
        """For other modules (inside their transaction): the account a method defaults to."""
        current = await self._defaults.get_by_method(user_id, payment_method, lock=False)
        if current is None or current.deleted_at is not None:
            return None
        return current.account_id

    async def list_in_transaction(self, user_id: uuid.UUID) -> list[Account]:
        """For other modules: every live account, archived ones included."""
        return await self._accounts.list_all(user_id, include_archived=True)

    async def defaults_in_transaction(self, user_id: uuid.UUID) -> dict[str, uuid.UUID]:
        """For other modules: payment method -> default account."""
        return {d.payment_method: d.account_id for d in await self._defaults.list_all(user_id)}

    # ---- payment-method defaults ----------------------------------------------------------

    async def list_defaults(self, user: CurrentUser) -> list[PaymentMethodDefault]:
        async with user_transaction(self._session, user.id):
            return await self._defaults.list_all(user.id)

    async def put_defaults(
        self, user: CurrentUser, body: PaymentDefaultsPut
    ) -> list[PaymentMethodDefault]:
        async with user_transaction(self._session, user.id):
            for item in body.defaults:
                account = await self.ensure_usable(user.id, item.account_id)
                if not type_allowed_for_method(item.payment_method, account.type):
                    raise PaymentDefaultTypeMismatchError(
                        f"{item.payment_method} cannot default to a {account.type} account"
                    )
                current = await self._defaults.get_by_method(user.id, item.payment_method)
                if current is None:
                    row = PaymentMethodDefault(
                        id=item.id or uuid7(),
                        payment_method=item.payment_method,
                        account_id=item.account_id,
                    )
                    await self._defaults.save(user.id, row, is_new=True)
                elif current.account_id != item.account_id or current.deleted_at is not None:
                    current.account_id = item.account_id
                    current.deleted_at = None
                    await self._defaults.save(user.id, current, is_new=False)
            return await self._defaults.list_all(user.id)

    # ---- helpers --------------------------------------------------------------------------

    async def _require(
        self, user_id: uuid.UUID, account_id: uuid.UUID, *, lock: bool = False
    ) -> Account:
        account = await self._accounts.get(user_id, account_id, lock=lock)
        if account is None:
            raise NotFoundError("Account not found")
        return account

    async def _check_change(
        self, user_id: uuid.UUID, account: Account, new_type: str, new_archived: bool
    ) -> None:
        """Reject edits that would leave a payment-method default pointing at a bad account."""
        methods = await self._defaults.methods_using(user_id, account.id)
        if not methods:
            return
        if new_archived and not account.is_archived:
            raise AccountIsPaymentDefaultError(
                "Choose another default account before archiving this one", methods=methods
            )
        broken = methods_broken_by_type(methods, new_type)
        if broken:
            raise AccountTypeInUseError(methods=broken)
