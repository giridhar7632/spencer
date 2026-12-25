"""Ledger rules. Pure functions: no database, no web framework.

One row per financial event (plan section 5). How each type moves money:

    type        from_account   to_account            category        effect
    EXPENSE     required*      none                  required*       from -amount; is spending
    INCOME      none           required              none            to +amount
    TRANSFER    required       required, != from     none            moves money; not spending
    INVESTMENT  required*      required (INVESTMENT)  optional       moves money; not spending
    REFUND      none           required              required        to +amount; reduces spending

    * may be missing only for rows imported from Notion (history is never invented).

Paying a credit-card bill is a TRANSFER from the bank to the card, so a card purchase is counted
as spending exactly once: when it is made.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from app.core.errors import ConflictError, UnprocessableError

TransactionType = Literal["EXPENSE", "INCOME", "TRANSFER", "INVESTMENT", "REFUND"]
TRANSACTION_TYPES: tuple[str, ...] = ("EXPENSE", "INCOME", "TRANSFER", "INVESTMENT", "REFUND")
SOURCES: tuple[str, ...] = ("MANUAL", "VOICE", "RECURRING", "NOTION_IMPORT")
CLIENT_SOURCES: tuple[str, ...] = ("MANUAL", "VOICE")
STATUSES: tuple[str, ...] = ("POSTED", "PENDING_APPROVAL", "SKIPPED")

# 1 billion rupees. Far beyond a personal transaction; keeps sums well inside BIGINT.
MAX_AMOUNT_PAISE = 100_000_000_000

# Which side of the transaction a payment method's default account fills in.
InferenceSide = Literal["from", "to"]
_INFERENCE_SIDE: dict[str, InferenceSide | None] = {
    "EXPENSE": "from",
    "INVESTMENT": "from",
    "REFUND": "to",  # money comes back to the account that paid
    "INCOME": "to",
    "TRANSFER": None,  # both accounts are always chosen explicitly
}

# Category kind each type accepts (None = the type takes no category).
_CATEGORY_KIND: dict[str, str | None] = {
    "EXPENSE": "EXPENSE",
    "REFUND": "EXPENSE",
    "INVESTMENT": "INVESTMENT",
    "INCOME": None,
    "TRANSFER": None,
}


class LedgerShapeError(UnprocessableError):
    code = "LEDGER_INVALID_SHAPE"
    title = "Fields do not fit the transaction type"


class InvalidTransferError(LedgerShapeError):
    code = "LEDGER_INVALID_TRANSFER"
    title = "A transfer needs two different accounts"


class CategoryKindMismatchError(UnprocessableError):
    code = "CATEGORY_KIND_MISMATCH"
    title = "Category kind does not fit the transaction type"


class InvestmentAccountRequiredError(UnprocessableError):
    code = "INVESTMENT_ACCOUNT_REQUIRED"
    title = "An investment must go into an INVESTMENT account"


class RefundTargetInvalidError(UnprocessableError):
    code = "REFUND_TARGET_INVALID"
    title = "Only a live expense can be refunded"


class RefundExceedsOriginalError(UnprocessableError):
    code = "REFUND_EXCEEDS_ORIGINAL"
    title = "Refunds would exceed the original expense"


class TransactionHasRefundsError(ConflictError):
    code = "TRANSACTION_HAS_REFUNDS"
    title = "The expense has refunds; change or delete them first"


@dataclass(frozen=True, slots=True)
class ImportedTransaction:
    """One historical row from an import, already validated by the importer."""

    id: uuid.UUID
    type: str  # EXPENSE or INVESTMENT
    amount_paise: int
    occurred_on: date
    description: str
    notes: str | None
    category_id: uuid.UUID | None
    payment_method: str | None
    from_account_id: uuid.UUID | None
    to_account_id: uuid.UUID | None
    trip_id: uuid.UUID | None
    created_at: datetime | None  # Notion's "Created"; None means "now"
    import_batch_id: uuid.UUID
    import_row_number: int


@dataclass(frozen=True, slots=True)
class LedgerShape:
    """The fields that decide whether a transaction is well-formed."""

    type: str
    from_account_id: uuid.UUID | None
    to_account_id: uuid.UUID | None
    category_id: uuid.UUID | None
    income_source_id: uuid.UUID | None
    refund_of_transaction_id: uuid.UUID | None
    source: str


def inference_side(transaction_type: str) -> InferenceSide | None:
    return _INFERENCE_SIDE[transaction_type]


def required_category_kind(transaction_type: str) -> str | None:
    return _CATEGORY_KIND[transaction_type]


def _fail(message: str, field: str) -> LedgerShapeError:
    return LedgerShapeError(message, field=field)


def validate_shape(shape: LedgerShape) -> None:
    """Raise if the fields do not fit the type. Mirrors the CHECK constraints in Postgres."""
    t = shape.type
    imported = shape.source == "NOTION_IMPORT"
    if t not in TRANSACTION_TYPES:
        raise _fail(f"unknown type {t!r}", "type")
    if shape.income_source_id is not None and t != "INCOME":
        raise _fail("only income has an income source", "income_source_id")
    if shape.refund_of_transaction_id is not None and t != "REFUND":
        raise _fail("only a refund can point at an original expense", "refund_of_transaction_id")

    if t == "EXPENSE":
        if shape.to_account_id is not None:
            raise _fail("an expense has no destination account", "to_account_id")
        if not imported and shape.from_account_id is None:
            raise _fail("an expense needs the account it was paid from", "from_account_id")
        if not imported and shape.category_id is None:
            raise _fail("an expense needs a category", "category_id")
    elif t == "INCOME":
        if shape.from_account_id is not None:
            raise _fail("income has no source account", "from_account_id")
        if shape.to_account_id is None:
            raise _fail("income needs the account it was paid into", "to_account_id")
        if shape.category_id is not None:
            raise _fail("income has no category", "category_id")
    elif t == "TRANSFER":
        if shape.from_account_id is None or shape.to_account_id is None:
            raise InvalidTransferError("a transfer needs both accounts", field="to_account_id")
        if shape.from_account_id == shape.to_account_id:
            raise InvalidTransferError("from and to accounts must differ", field="to_account_id")
        if shape.category_id is not None:
            raise _fail("a transfer has no category", "category_id")
    elif t == "INVESTMENT":
        if shape.to_account_id is None:
            raise _fail("an investment needs the investment account", "to_account_id")
        if not imported and shape.from_account_id is None:
            raise _fail("an investment needs the account it was paid from", "from_account_id")
        if shape.from_account_id is not None and shape.from_account_id == shape.to_account_id:
            raise _fail("from and to accounts must differ", "to_account_id")
    elif t == "REFUND":
        if shape.from_account_id is not None:
            raise _fail("a refund has no source account", "from_account_id")
        if shape.to_account_id is None:
            raise _fail("a refund needs the account it was paid back to", "to_account_id")
        if shape.category_id is None:
            raise _fail("a refund needs a category", "category_id")


def check_category_kind(transaction_type: str, category_kind: str) -> None:
    expected = required_category_kind(transaction_type)
    if expected is not None and category_kind != expected:
        raise CategoryKindMismatchError(
            f"{transaction_type} needs a {expected} category", field="category_id"
        )


def check_refund_capacity(original_paise: int, refunded_paise: int, refund_paise: int) -> None:
    """`refunded_paise` excludes the refund being saved."""
    if refunded_paise + refund_paise > original_paise:
        raise RefundExceedsOriginalError(remaining_paise=max(original_paise - refunded_paise, 0))


def postings(
    transaction_type: str,
    from_account_id: uuid.UUID | None,
    to_account_id: uuid.UUID | None,
    amount_paise: int,
) -> list[tuple[uuid.UUID, int]]:
    """Account deltas for one transaction. Mirrors the `app.ledger_entries` view."""
    out: list[tuple[uuid.UUID, int]] = []
    if from_account_id is not None:
        out.append((from_account_id, -amount_paise))
    if to_account_id is not None:
        out.append((to_account_id, amount_paise))
    return out
