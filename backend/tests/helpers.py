"""Small builders so tests read as intent, not JSON."""

import uuid
from typing import Any

from app.core.ids import uuid7


def new_id() -> str:
    return str(uuid7())


def account(name: str = "HDFC Savings", type_: str = "BANK", **overrides: Any) -> dict[str, Any]:
    return {"name": name, "type": type_, **overrides}


def category(name: str = "Food", kind: str = "EXPENSE", **overrides: Any) -> dict[str, Any]:
    return {"name": name, "kind": kind, **overrides}


def as_uuid(value: str) -> uuid.UUID:
    return uuid.UUID(value)
