import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Path, Query, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.modules.imports.csv_io import MAX_FILE_BYTES
from app.modules.imports.models import ImportBatch, ImportRow
from app.modules.imports.schemas import (
    ImportBatchList,
    ImportBatchListItem,
    ImportBatchOut,
    ImportRowOut,
    ImportRowsPage,
    MappingPut,
    RowPatch,
    RowStatus,
)
from app.modules.imports.service import ImportService, ImportTooLargeError
from app.modules.users.deps import AuthenticatedUser

router = APIRouter(prefix="/imports", tags=["imports"])
SessionDep = Annotated[AsyncSession, Depends(get_session)]
RowNumber = Annotated[int, Path(ge=1, le=50_000)]


def batch_out(batch: ImportBatch) -> ImportBatchOut:
    meta = batch.source_meta
    return ImportBatchOut(
        id=batch.id,
        status=batch.status,
        filename=batch.filename,
        file_sha256=batch.file_sha256,
        headers=meta["headers"],
        row_count=meta["row_count"],
        sample=meta["sample"],
        column_mapping=batch.column_mapping,
        options=batch.options,
        preview=batch.validation_stats,
        summary=batch.summary,
        created_at=batch.created_at,
        validated_at=batch.validated_at,
        committed_at=batch.committed_at,
        rolled_back_at=batch.rolled_back_at,
    )


def row_out(row: ImportRow, headers: list[str]) -> ImportRowOut:
    return ImportRowOut(
        row_number=row.row_number,
        status=row.status,
        included=row.included,
        raw=dict(zip(headers, row.raw, strict=False)),
        parsed=row.parsed,
        errors=row.errors or [],
        duplicate_of=row.duplicate_of,
        transaction_id=row.transaction_id,
    )


async def _read_limited(upload: UploadFile) -> bytes:
    data = await upload.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ImportTooLargeError("file is larger than 5 MB")
    return data


@router.post("", response_model=ImportBatchOut, status_code=status.HTTP_201_CREATED)
async def upload(
    user: AuthenticatedUser,
    session: SessionDep,
    file: Annotated[UploadFile, File(description="Notion Expenses export (CSV)")],
    categories_file: Annotated[
        UploadFile | None, File(description="Optional Notion Categories export (CSV)")
    ] = None,
) -> ImportBatchOut:
    """Store the file and suggest a column mapping. Nothing is imported yet."""
    data = await _read_limited(file)
    categories = await _read_limited(categories_file) if categories_file else None
    batch = await ImportService(session).upload(user, file.filename, data, categories)
    return batch_out(batch)


@router.get("", response_model=ImportBatchList)
async def list_imports(
    user: AuthenticatedUser,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ImportBatchList:
    batches = await ImportService(session).list_batches(user, limit)
    return ImportBatchList(
        items=[
            ImportBatchListItem(
                id=b.id,
                status=b.status,
                filename=b.filename,
                row_count=b.source_meta["row_count"],
                imported=(b.summary or {}).get("imported"),
                created_at=b.created_at,
                committed_at=b.committed_at,
                rolled_back_at=b.rolled_back_at,
            )
            for b in batches
        ]
    )


@router.get("/{batch_id}", response_model=ImportBatchOut)
async def get_import(
    batch_id: uuid.UUID, user: AuthenticatedUser, session: SessionDep
) -> ImportBatchOut:
    return batch_out(await ImportService(session).get(user, batch_id))


@router.put("/{batch_id}/mapping", response_model=ImportBatchOut)
async def set_mapping(
    batch_id: uuid.UUID, body: MappingPut, user: AuthenticatedUser, session: SessionDep
) -> ImportBatchOut:
    """Choose which column means what, and how payment methods map to accounts.

    Changing the mapping after validation discards the validation (and any row choices).
    """
    return batch_out(await ImportService(session).set_mapping(user, batch_id, body))


@router.post("/{batch_id}/validate", response_model=ImportBatchOut)
async def validate(
    batch_id: uuid.UUID, user: AuthenticatedUser, session: SessionDep
) -> ImportBatchOut:
    """Check every row and build the preview. The ledger is not touched."""
    return batch_out(await ImportService(session).validate(user, batch_id))


@router.get("/{batch_id}/rows", response_model=ImportRowsPage)
async def list_rows(
    batch_id: uuid.UUID,
    user: AuthenticatedUser,
    session: SessionDep,
    status_filter: Annotated[RowStatus | None, Query(alias="status")] = None,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> ImportRowsPage:
    batch, rows = await ImportService(session).rows_page(
        user, batch_id, status_filter, after, limit
    )
    headers = batch.source_meta["headers"]
    return ImportRowsPage(
        items=[row_out(r, headers) for r in rows],
        next_after=rows[-1].row_number if len(rows) == limit else None,
    )


@router.patch("/{batch_id}/rows/{row_number}", response_model=ImportRowOut)
async def set_row(
    batch_id: uuid.UUID,
    row_number: RowNumber,
    body: RowPatch,
    user: AuthenticatedUser,
    session: SessionDep,
) -> ImportRowOut:
    """Include or skip one row (e.g. keep a flagged duplicate, or drop a row)."""
    service = ImportService(session)
    row = await service.set_row_included(user, batch_id, row_number, body.included)
    batch = await service.get(user, batch_id)
    return row_out(row, batch.source_meta["headers"])


@router.post("/{batch_id}/commit", response_model=ImportBatchOut)
async def commit(
    batch_id: uuid.UUID, user: AuthenticatedUser, session: SessionDep
) -> ImportBatchOut:
    """Write the included rows to the ledger in one transaction, reconciled to the paisa."""
    return batch_out(await ImportService(session).commit(user, batch_id))


@router.post("/{batch_id}/rollback", response_model=ImportBatchOut)
async def rollback(
    batch_id: uuid.UUID, user: AuthenticatedUser, session: SessionDep
) -> ImportBatchOut:
    """Remove everything this import added. The deletions sync to the phone."""
    return batch_out(await ImportService(session).rollback(user, batch_id))


_CSV: dict[int | str, dict[str, Any]] = {200: {"content": {"text/csv": {}}}}


@router.get("/{batch_id}/export", response_class=Response, responses=_CSV)
async def export(batch_id: uuid.UUID, user: AuthenticatedUser, session: SessionDep) -> Response:
    """The imported transactions as CSV, in Notion's format (current values, edits included)."""
    batch, content = await ImportService(session).export_csv(user, batch_id)
    name = f"spencer-import-{batch.id}.csv"
    return Response(
        content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
