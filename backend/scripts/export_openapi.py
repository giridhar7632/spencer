"""Write the OpenAPI schema to shared/openapi.json, the contract the mobile app is typed from.

python scripts/export_openapi.py          # rewrite the file
python scripts/export_openapi.py --check  # exit 1 if the committed file is out of date (CI)
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import Settings
from app.main import create_app

TARGET = Path(__file__).resolve().parents[2] / "shared" / "openapi.json"


def render() -> str:
    # No database or Supabase is contacted: the schema comes from the routes alone.
    app = create_app(Settings(environment="test"))
    return json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    schema = render()
    if args.check:
        if not TARGET.exists() or TARGET.read_text() != schema:
            print("shared/openapi.json is out of date: run python scripts/export_openapi.py")
            return 1
        print("shared/openapi.json is up to date")
        return 0
    TARGET.write_text(schema)
    print(f"wrote {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
