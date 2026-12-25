from pathlib import Path
from typing import Any

import httpx

from tests.ledger_setup import API, Ledger

SAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "notion" / "sample_expenses.csv"
HEADER = "Date,Name,Category,Amount,Notes,Receipt,Created,Payment Method,Trip"


def csv_of(*rows: str) -> bytes:
    return ("\n".join([HEADER, *rows]) + "\n").encode()


def line(
    name: str = "tea",
    amount: str = "₹20.00",
    day: str = "August 1, 2025",
    category: str = "Food",
    method: str = "UPI",
    created: str = "August 1, 2025 9:00 AM",
    trip: str = "",
    notes: str = "",
) -> str:
    cells = [
        f'"{day}"',
        name,
        category,
        f'"{amount}"',
        f'"{notes}"',
        "",
        f'"{created}"',
        method,
        trip,
    ]
    return ",".join(cells)


async def upload(
    ledger: Ledger, data: bytes, categories: bytes | None = None, name: str = "expenses.csv"
) -> httpx.Response:
    files: dict[str, Any] = {"file": (name, data, "text/csv")}
    if categories is not None:
        files["categories_file"] = ("categories.csv", categories, "text/csv")
    return await ledger.api.post(f"{API}/imports", headers=ledger.headers, files=files)


async def confirm(ledger: Ledger, batch: dict[str, Any], **option_overrides: Any) -> httpx.Response:
    options = batch["options"] | option_overrides
    return await ledger.api.put(
        f"{API}/imports/{batch['id']}/mapping",
        headers=ledger.headers,
        json={"mapping": batch["column_mapping"], "options": options},
    )


async def post(ledger: Ledger, batch_id: str, action: str) -> httpx.Response:
    return await ledger.api.post(f"{API}/imports/{batch_id}/{action}", headers=ledger.headers)


async def validated(ledger: Ledger, data: bytes, **option_overrides: Any) -> dict[str, Any]:
    r = await upload(ledger, data)
    assert r.status_code == 201, r.text
    r = await confirm(ledger, r.json(), **option_overrides)
    assert r.status_code == 200, r.text
    r = await post(ledger, r.json()["id"], "validate")
    assert r.status_code == 200, r.text
    return dict(r.json())


async def committed(ledger: Ledger, data: bytes, **option_overrides: Any) -> dict[str, Any]:
    batch = await validated(ledger, data, **option_overrides)
    r = await post(ledger, batch["id"], "commit")
    assert r.status_code == 200, r.text
    return dict(r.json())
