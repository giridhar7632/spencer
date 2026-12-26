import uuid
from datetime import date, datetime
from typing import Any, ClassVar

from sqlalchemy import func, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.errors import (
    AppError,
    ConflictError,
    DuplicateNameError,
    IdInUseError,
    UnprocessableError,
)
from app.shared.change_recorder import ChangeRecorder
from app.shared.sync_columns import SyncColumns

UNIQUE_VIOLATION = "23505"
FOREIGN_KEY_VIOLATION = "23503"
CHECK_VIOLATION = "23514"


class ReferenceNotFoundError(UnprocessableError):
    code = "REFERENCE_NOT_FOUND"
    title = "A referenced record does not exist"


class ConstraintViolationError(UnprocessableError):
    code = "CONSTRAINT_VIOLATION"
    title = "Value violates a database constraint"


def pg_error_details(exc: IntegrityError) -> tuple[str | None, str | None]:
    """(sqlstate, constraint name) from the driver error wrapped by SQLAlchemy."""
    cause = getattr(exc.orig, "__cause__", None)
    return getattr(cause, "sqlstate", None), getattr(cause, "constraint_name", None)


class BaseRepository[ModelT: SyncColumns]:
    """Data access for one synced table. Every write goes through `save`.

    `save` stamps the sync columns (version, server_seq, timestamps). Nothing else may write to
    these tables, otherwise changes would be invisible to `/sync/pull` (plan section 8).
    All reads are scoped by user_id; row-level security is a second line of defence.
    """

    model: ClassVar[type[Any]]  # set by subclasses
    has_unique_name: ClassVar[bool] = False

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self._recorder = ChangeRecorder(session)

    async def get(
        self,
        user_id: uuid.UUID,
        entity_id: uuid.UUID,
        *,
        include_deleted: bool = False,
        lock: bool = False,
    ) -> ModelT | None:
        model = self.model
        stmt = select(model).where(model.user_id == user_id, model.id == entity_id)
        if not include_deleted:
            stmt = stmt.where(model.deleted_at.is_(None))
        if lock:
            stmt = stmt.with_for_update()
        result = await self.session.execute(stmt)
        found: ModelT | None = result.scalar_one_or_none()
        return found

    @staticmethod
    def apply_changes(entity: ModelT, values: dict[str, Any]) -> bool:
        """Set only the fields that differ. Returns whether anything changed."""
        changed = False
        for field, value in values.items():
            if getattr(entity, field) != value:
                setattr(entity, field, value)
                changed = True
        return changed

    async def save(
        self,
        user_id: uuid.UUID,
        entity: ModelT,
        *,
        is_new: bool,
        client_updated_at: datetime | None = None,
    ) -> ModelT:
        # The caller has already edited `entity`; autoflush would write it before it is stamped.
        with self.session.no_autoflush:
            if self.has_unique_name:
                await self._check_name_free(user_id, entity)
            entity.server_seq = await self._recorder.next_seq(user_id)
        now = utcnow()
        entity.user_id = user_id
        entity.client_updated_at = client_updated_at or now
        entity.updated_at = now
        if is_new:
            entity.version = 1
            entity.created_at = now
            entity.deleted_at = None
            self.session.add(entity)
        else:
            entity.version += 1
        try:
            await self.session.flush()
        except IntegrityError as exc:
            # The transaction is unusable now (SQLAlchemy rolls it back), so translate the
            # error from what Postgres reported without running more queries.
            raise self._translate(exc) from exc
        return entity

    async def _check_name_free(self, user_id: uuid.UUID, entity: ModelT) -> None:
        """Friendly DUPLICATE_NAME with the existing id (sync uses it to remap local ids).

        The partial unique index is still the real guarantee; a concurrent insert that slips past
        this check gets a plain 409 from `_translate`.
        """
        if entity.deleted_at is not None:
            return  # tombstones do not hold a name
        name: str = entity.name  # type: ignore[attr-defined]
        existing = await self.find_id_by_name(user_id, name)
        if existing is not None and existing != entity.id:
            raise DuplicateNameError(existing_id=str(existing))

    def _translate(self, exc: IntegrityError) -> AppError:
        sqlstate, constraint = pg_error_details(exc)
        table = self.model.__tablename__
        if sqlstate == UNIQUE_VIOLATION:
            if constraint == f"pk_{table}":
                return IdInUseError()
            if constraint == f"ux_{table}_name":
                return DuplicateNameError()
            return ConflictError(constraint=constraint)
        if sqlstate == FOREIGN_KEY_VIOLATION:
            return ReferenceNotFoundError()
        if sqlstate == CHECK_VIOLATION:
            return ConstraintViolationError(constraint=constraint)
        raise exc

    async def find_id_by_name(self, user_id: uuid.UUID, name: str) -> uuid.UUID | None:
        model = self.model
        result = await self.session.execute(
            select(model.id).where(
                model.user_id == user_id,
                func.lower(model.name) == name.lower(),
                model.deleted_at.is_(None),
            )
        )
        found: uuid.UUID | None = result.scalar_one_or_none()
        return found

    # ---- sync ------------------------------------------------------------------------------

    async def changes_since(self, user_id: uuid.UUID, cursor: int, limit: int) -> list[ModelT]:
        """Rows (tombstones included) changed after `cursor`, oldest change first."""
        model = self.model
        result = await self.session.execute(
            select(model)
            .where(model.user_id == user_id, model.server_seq > cursor)
            .order_by(model.server_seq)
            .limit(limit)
        )
        return list(result.scalars())


def to_record(entity: Any) -> dict[str, Any]:
    """A row as the JSON the sync API sends: every column except user_id, JSON-friendly."""
    out: dict[str, Any] = {}
    for column in inspect(type(entity)).columns:
        if column.key == "user_id":
            continue
        value = getattr(entity, column.key)
        if isinstance(value, uuid.UUID):
            value = str(value)
        elif isinstance(value, datetime | date):
            value = value.isoformat()
        out[column.key] = value
    return out
