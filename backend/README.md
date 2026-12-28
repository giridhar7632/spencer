# Spencer backend

Everything installs into `backend/.venv`. Delete that folder to remove all of it.

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install uv
export UV_CACHE_DIR="$PWD/.venv/.uv-cache"   # keep uv's cache inside the venv
uv sync --active --inexact                    # app + dev deps (incl. embedded Postgres for tests)

ruff check . && ruff format --check . && mypy && lint-imports
pytest                                        # starts a throwaway Postgres automatically
```

Run the API against a Postgres of your choice:

```bash
cp .env.example .env       # edit DATABASE_URL
alembic upgrade head
uvicorn app.main:create_app --factory --reload
curl localhost:8000/api/v1/health/ready
```

Or with Docker: `docker compose up --build` from the repo root.

## Auth

`SUPABASE_URL` selects the project whose tokens are accepted. The issuer and JWKS URL derive from it.
The API connects as the restricted `app_rw` role; run migrations as the owner role. On
Supabase, give that role a login once in the SQL editor
(`ALTER ROLE app_rw LOGIN PASSWORD '...';`) and put it in `DATABASE_URL`.

## Admin commands

```bash
python -m app.cli seed-categories --user-id <users.id>   # the 13 defaults; Flat and Home inactive
python -m app.cli import-notion --user-id <id> --file Expenses.csv [--categories-file Categories.csv]
                                                        # preview only; add --commit to import
python -m app.cli rollback-import --user-id <id> --batch-id <batch id>
```
