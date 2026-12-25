# Spencer backend

Everything installs into `backend/.venv`. Delete that folder to remove all of it.

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install uv
export UV_CACHE_DIR="$PWD/.venv/.uv-cache"   # keep uv's cache inside the venv
uv sync --active --inexact                    # app + dev deps (incl. embedded Postgres for tests)

ruff check . && ruff format --check . && mypy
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
