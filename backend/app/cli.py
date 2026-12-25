"""Developer/admin commands: `python -m app.cli <command>`.

Every command goes through the same services as the API, as the same restricted database role.
"""

import argparse
import asyncio
import sys
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.db import build_engine, build_sessionmaker
from app.core.errors import AppError
from app.core.money import format_inr
from app.modules.categories.service import CategoryService
from app.modules.imports.schemas import MappingPut
from app.modules.imports.service import ImportService
from app.modules.users.service import UserService


async def seed_categories(user_id: uuid.UUID) -> tuple[int, int]:
    engine = build_engine(get_settings())
    try:
        async with build_sessionmaker(engine)() as session:
            return await CategoryService(session).seed_defaults(user_id)
    finally:
        await engine.dispose()


def _print_preview(preview: dict[str, Any]) -> None:
    counts = preview["status_counts"]
    print(
        f"rows: {counts['VALID']} valid, {counts['POSSIBLE_DUPLICATE']} possible duplicates, "
        f"{counts['LIKELY_DUPLICATE']} likely duplicates (skipped), {counts['INVALID']} invalid"
    )
    included = preview["included"]
    print(f"to import: {included['count']} rows, {format_inr(included['total_paise'])}")
    print(f"file total: {format_inr(preview['raw']['total_paise'])}")
    for c in preview["categories_to_create"]:
        state = "" if c["is_active"] else " (inactive)"
        print(f"  new category: {c['name']} [{c['kind']}]{state}")
    for name in preview["trips_to_create"]:
        print(f"  new trip: {name}")
    if preview["rows_without_payment_method"]:
        print(f"  rows without a payment method: {preview['rows_without_payment_method']}")
    for u in preview["inactive_category_usage"]:
        print(
            f"  inactive category {u['category']!r} used {u['count']}x "
            f"({u['first_date']} to {u['last_date']})"
        )
    for bad in preview["invalid_rows"][:20]:
        reasons = "; ".join(f"{e['field']}: {e['message']}" for e in bad["errors"])
        print(f"  row {bad['row_number']}: {reasons}")


def _print_summary(summary: dict[str, Any]) -> None:
    print(
        f"imported {summary['imported']} rows ({format_inr(summary['total_paise'])}), "
        f"skipped {summary['skipped']}, invalid {summary['invalid']}"
    )
    for c in summary["by_category"]:
        name = c["category"] or "Uncategorised"
        print(f"  {name}: {c['count']} rows, {format_inr(c['total_paise'])}")
    for m in summary["by_payment_method"]:
        print(f"  {m['payment_method']}: {m['count']} rows, {format_inr(m['total_paise'])}")
    ledger = summary["reconciliation"]["ledger"]
    print(f"reconciled: ledger holds {ledger['count']} rows, {format_inr(ledger['total_paise'])}")


async def import_notion(
    user_id: uuid.UUID,
    file: Path,
    categories_file: Path | None,
    *,
    commit: bool,
) -> uuid.UUID:
    # Small files, read once before any database work.
    data = file.read_bytes()  # noqa: ASYNC240
    categories = categories_file.read_bytes() if categories_file else None  # noqa: ASYNC240
    engine = build_engine(get_settings())
    try:
        async with build_sessionmaker(engine)() as session:
            user = await UserService(session).get_current(user_id)
            service = ImportService(session)
            batch = await service.upload(user, file.name, data, categories)
            print(f"batch {batch.id}: {batch.source_meta['row_count']} rows read")
            body = MappingPut.model_validate(
                {"mapping": batch.column_mapping, "options": batch.options}
            )
            await service.set_mapping(user, batch.id, body)
            batch = await service.validate(user, batch.id)
            _print_preview(batch.validation_stats or {})
            if commit:
                batch = await service.commit(user, batch.id)
                _print_summary(batch.summary or {})
            else:
                print("dry run: nothing imported (run again with --commit)")
            return batch.id
    finally:
        await engine.dispose()


async def rollback_import(user_id: uuid.UUID, batch_id: uuid.UUID) -> dict[str, Any]:
    engine = build_engine(get_settings())
    try:
        async with build_sessionmaker(engine)() as session:
            user = await UserService(session).get_current(user_id)
            batch = await ImportService(session).rollback(user, batch_id)
            return dict((batch.summary or {})["rolled_back"])
    finally:
        await engine.dispose()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)

    seed = commands.add_parser(
        "seed-categories", help="Create the default categories for a user (idempotent)"
    )
    seed.add_argument("--user-id", type=uuid.UUID, required=True)

    notion = commands.add_parser("import-notion", help="Import a Notion Expenses CSV export")
    notion.add_argument("--user-id", type=uuid.UUID, required=True)
    notion.add_argument("--file", type=Path, required=True)
    notion.add_argument("--categories-file", type=Path)
    notion.add_argument(
        "--commit", action="store_true", help="write to the ledger (default: preview only)"
    )

    undo = commands.add_parser("rollback-import", help="Remove everything an import added")
    undo.add_argument("--user-id", type=uuid.UUID, required=True)
    undo.add_argument("--batch-id", type=uuid.UUID, required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "seed-categories":
            created, skipped = asyncio.run(seed_categories(args.user_id))
            print(f"categories: {created} created, {skipped} already existed")
        elif args.command == "import-notion":
            asyncio.run(
                import_notion(args.user_id, args.file, args.categories_file, commit=args.commit)
            )
        elif args.command == "rollback-import":
            result = asyncio.run(rollback_import(args.user_id, args.batch_id))
            print(
                f"rolled back: {result['transactions']} transactions, "
                f"{len(result['categories_removed'])} categories, "
                f"{len(result['trips_removed'])} trips removed"
            )
    except AppError as exc:
        print(f"error {exc.code}: {exc.detail} {exc.extra or ''}".rstrip(), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
