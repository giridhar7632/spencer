"""The export zip, built from plain records. Pure (no database), so it is tested directly.

The phone builds the same layout offline (mobile/src/features/export.ts):
    README.txt                 what each file is
    profile.json               your profile
    data.json                  every record, exactly as stored
    <entity>.csv               one table per entity, for spreadsheets
CSV cells that a spreadsheet would run as a formula are escaped (CSV injection).
"""

import io
import json
import uuid
import zipfile
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.modules.imports.csv_io import write_csv

FILES = {
    "account": "accounts",
    "payment_method_default": "payment_method_defaults",
    "category": "categories",
    "trip": "trips",
    "income_source": "income_sources",
    "recurring_transaction": "recurring_transactions",
    "transaction": "transactions",
}

README = """Spencer data export
Generated {generated}.

profile.json   your profile
data.json      every record exactly as stored (amounts are in paise: 45000 = Rs 450)
*.csv          the same records as spreadsheets, one file per kind of record

Cells starting with = + - @ are prefixed with ' so spreadsheets don't run them as formulas.
"""


def _plain(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, uuid.UUID | Decimal):
        return str(value)
    raise TypeError(f"cannot export {type(value).__name__}")


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime | date):
        return value.isoformat()
    return str(value)


def _columns(records: list[dict[str, Any]]) -> list[str]:
    keys = sorted({k for r in records for k in r})
    return ["id", *[k for k in keys if k != "id"]] if "id" in keys else keys


def build_export(
    profile: dict[str, Any], data: dict[str, list[dict[str, Any]]], generated: datetime
) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", README.format(generated=generated.isoformat(timespec="seconds")))
        z.writestr(
            "profile.json", json.dumps(profile, default=_plain, indent=2, ensure_ascii=False)
        )
        z.writestr("data.json", json.dumps(data, default=_plain, indent=2, ensure_ascii=False))
        for entity, records in data.items():
            columns = _columns(records)
            rows = [[_cell(r.get(c)) for c in columns] for r in records]
            z.writestr(f"{FILES.get(entity, entity)}.csv", write_csv(columns, rows))
    return out.getvalue()
