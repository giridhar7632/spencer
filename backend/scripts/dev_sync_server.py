"""A real Spencer API on localhost for the mobile sync integration test.

    cd backend && source .venv/bin/activate && python scripts/dev_sync_server.py [--port 8765]

Starts a throwaway Postgres (pgserver, deleted on exit), migrates it, and serves the real app
with locally signed test tokens instead of Supabase. It prints two lines the test reads:

    SPENCER_API_URL=http://127.0.0.1:8765
    SPENCER_TEST_TOKEN=<a bearer token for one test user, valid for an hour>

Then, in another terminal:

    cd mobile && SPENCER_API_URL=... SPENCER_TEST_TOKEN=... npx jest sync.integration

Never point this at a real database; it drops and recreates the schema.
"""

import argparse
import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path

import asyncpg
import pgserver
import uvicorn
from sqlalchemy.engine import make_url

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import Settings
from app.core.security import TokenVerifier
from app.main import create_app
from tests import db_helpers
from tests.jwt_factory import JwtFactory


async def serve(port: int) -> None:
    pgdata = Path(tempfile.mkdtemp(prefix="spencer-dev-", dir="/tmp"))
    server = pgserver.get_server(pgdata, cleanup_mode="delete")
    try:
        admin_url = server.get_uri().replace("postgresql://", "postgresql+asyncpg://", 1)
        os.environ["DATABASE_URL"] = admin_url
        await db_helpers.reset_schema(admin_url)
        await db_helpers.upgrade("head")
        password = "dev"  # a throwaway local database, deleted on exit
        admin = await asyncpg.connect(admin_url.replace("+asyncpg", ""))
        await admin.execute(f"ALTER ROLE app_rw LOGIN PASSWORD '{password}'")
        await admin.close()
        app_url = (
            make_url(admin_url)
            .set(username="app_rw", password=password)
            .render_as_string(hide_password=False)
        )
        jwt = JwtFactory()
        settings = Settings(
            environment="test",
            log_level="WARNING",
            database_url=app_url,
            supabase_url="https://test.supabase.co",  # the issuer JwtFactory signs for
        )
        app = create_app(settings, token_verifier=TokenVerifier(settings, fetcher=jwt.fetcher))
        token = jwt.token("sub-mobile-it", email="mobile@example.com", expires_in=3600)
        print(f"SPENCER_API_URL=http://127.0.0.1:{port}", flush=True)
        print(f"SPENCER_TEST_TOKEN={token}", flush=True)
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        await uvicorn.Server(config).serve()
    finally:
        server.cleanup()
        shutil.rmtree(pgdata, ignore_errors=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    asyncio.run(serve(parser.parse_args().port))
