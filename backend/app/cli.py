"""Developer/admin commands: `python -m app.cli <command>`.

The import-notion command arrives in Task 6.
"""

import argparse
import asyncio
import sys
import uuid
from collections.abc import Sequence

from app.core.config import get_settings
from app.core.db import build_engine, build_sessionmaker
from app.modules.categories.service import CategoryService


async def seed_categories(user_id: uuid.UUID) -> tuple[int, int]:
    engine = build_engine(get_settings())
    try:
        async with build_sessionmaker(engine)() as session:
            return await CategoryService(session).seed_defaults(user_id)
    finally:
        await engine.dispose()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    seed = commands.add_parser(
        "seed-categories", help="Create the default categories for a user (idempotent)"
    )
    seed.add_argument("--user-id", type=uuid.UUID, required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "seed-categories":
        created, skipped = asyncio.run(seed_categories(args.user_id))
        print(f"categories: {created} created, {skipped} already existed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
