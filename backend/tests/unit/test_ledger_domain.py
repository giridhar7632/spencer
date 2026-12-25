import uuid
from collections import defaultdict

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.modules.transactions.domain import (
    CategoryKindMismatchError,
    InvalidTransferError,
    LedgerShape,
    LedgerShapeError,
    RefundExceedsOriginalError,
    check_category_kind,
    check_refund_capacity,
    inference_side,
    postings,
    validate_shape,
)

BANK, CARD, CASH, INV = (uuid.UUID(int=i) for i in range(1, 5))
CAT, SRC, ORIG = uuid.UUID(int=10), uuid.UUID(int=11), uuid.UUID(int=12)


def shape(t: str, **kw: object) -> LedgerShape:
    base: dict[str, object] = {
        "type": t,
        "from_account_id": None,
        "to_account_id": None,
        "category_id": None,
        "income_source_id": None,
        "refund_of_transaction_id": None,
        "source": "MANUAL",
    }
    base.update(kw)
    return LedgerShape(**base)  # type: ignore[arg-type]


VALID = [
    shape("EXPENSE", from_account_id=CARD, category_id=CAT),
    shape("INCOME", to_account_id=BANK),
    shape("INCOME", to_account_id=BANK, income_source_id=SRC),
    shape("TRANSFER", from_account_id=BANK, to_account_id=CASH),
    shape("INVESTMENT", from_account_id=BANK, to_account_id=INV),
    shape("INVESTMENT", from_account_id=BANK, to_account_id=INV, category_id=CAT),
    shape("REFUND", to_account_id=CARD, category_id=CAT),
    shape("REFUND", to_account_id=CARD, category_id=CAT, refund_of_transaction_id=ORIG),
    # History is never invented: imports may lack the account or category.
    shape("EXPENSE", source="NOTION_IMPORT"),
    shape("EXPENSE", from_account_id=CASH, source="NOTION_IMPORT"),
    shape("INVESTMENT", to_account_id=INV, source="NOTION_IMPORT"),
]


@pytest.mark.parametrize("s", VALID)
def test_valid_shapes(s: LedgerShape) -> None:
    validate_shape(s)


INVALID = [
    (shape("EXPENSE", category_id=CAT), "from_account_id"),
    (shape("EXPENSE", from_account_id=CARD), "category_id"),
    (shape("EXPENSE", from_account_id=CARD, to_account_id=BANK, category_id=CAT), "to_account_id"),
    (shape("INCOME"), "to_account_id"),
    (shape("INCOME", from_account_id=BANK, to_account_id=CASH), "from_account_id"),
    (shape("INCOME", to_account_id=BANK, category_id=CAT), "category_id"),
    (shape("TRANSFER", from_account_id=BANK, to_account_id=BANK), "to_account_id"),
    (shape("TRANSFER", from_account_id=BANK), "to_account_id"),
    (shape("TRANSFER", to_account_id=BANK), "to_account_id"),
    (shape("TRANSFER", from_account_id=BANK, to_account_id=CASH, category_id=CAT), "category_id"),
    (shape("INVESTMENT", from_account_id=BANK), "to_account_id"),
    (shape("INVESTMENT", to_account_id=INV), "from_account_id"),
    (shape("INVESTMENT", from_account_id=INV, to_account_id=INV), "to_account_id"),
    (shape("REFUND", category_id=CAT), "to_account_id"),
    (shape("REFUND", to_account_id=CARD), "category_id"),
    (shape("REFUND", from_account_id=BANK, to_account_id=CARD, category_id=CAT), "from_account_id"),
    (
        shape("EXPENSE", from_account_id=CARD, category_id=CAT, income_source_id=SRC),
        "income_source_id",
    ),
    (
        shape("EXPENSE", from_account_id=CARD, category_id=CAT, refund_of_transaction_id=ORIG),
        "refund_of_transaction_id",
    ),
    # Import leniency is for missing history only, not for wrong shapes.
    (shape("EXPENSE", to_account_id=BANK, source="NOTION_IMPORT"), "to_account_id"),
    (shape("TRANSFER", from_account_id=BANK, source="NOTION_IMPORT"), "to_account_id"),
]


@pytest.mark.parametrize(("s", "field"), INVALID)
def test_invalid_shapes_name_the_field(s: LedgerShape, field: str) -> None:
    with pytest.raises(LedgerShapeError) as info:
        validate_shape(s)
    assert info.value.extra["field"] == field


def test_transfer_errors_have_their_own_code() -> None:
    with pytest.raises(InvalidTransferError) as info:
        validate_shape(shape("TRANSFER", from_account_id=BANK, to_account_id=BANK))
    assert info.value.code == "LEDGER_INVALID_TRANSFER"


def test_unknown_type() -> None:
    with pytest.raises(LedgerShapeError):
        validate_shape(shape("GIFT"))


@pytest.mark.parametrize(
    ("t", "side"),
    [
        ("EXPENSE", "from"),
        ("INVESTMENT", "from"),
        ("REFUND", "to"),
        ("INCOME", "to"),
        ("TRANSFER", None),
    ],
)
def test_payment_method_fills_the_right_side(t: str, side: str | None) -> None:
    assert inference_side(t) == side


@pytest.mark.parametrize(
    ("t", "kind", "ok"),
    [
        ("EXPENSE", "EXPENSE", True),
        ("EXPENSE", "INVESTMENT", False),
        ("REFUND", "EXPENSE", True),
        ("REFUND", "INVESTMENT", False),
        ("INVESTMENT", "INVESTMENT", True),
        ("INVESTMENT", "EXPENSE", False),
    ],
)
def test_category_kinds(t: str, kind: str, ok: bool) -> None:
    if ok:
        check_category_kind(t, kind)
    else:
        with pytest.raises(CategoryKindMismatchError):
            check_category_kind(t, kind)


def test_refund_capacity() -> None:
    check_refund_capacity(31200, 0, 9000)
    check_refund_capacity(31200, 22200, 9000)  # exactly the full amount is allowed
    with pytest.raises(RefundExceedsOriginalError) as info:
        check_refund_capacity(31200, 22200, 9001)
    assert info.value.extra["remaining_paise"] == 9000


# ---- property tests: the bookkeeping guarantees ----------------------------------------------

ACCOUNTS = [BANK, CARD, CASH, INV]
amounts = st.integers(min_value=1, max_value=10**11)


@st.composite
def ledger_event(draw: st.DrawFn) -> tuple[str, uuid.UUID | None, uuid.UUID | None, int]:
    t = draw(st.sampled_from(["EXPENSE", "INCOME", "TRANSFER", "INVESTMENT", "REFUND"]))
    a, b = draw(st.lists(st.sampled_from(ACCOUNTS), min_size=2, max_size=2, unique=True))
    amount = draw(amounts)
    sides = {
        "EXPENSE": (a, None),
        "INCOME": (None, a),
        "TRANSFER": (a, b),
        "INVESTMENT": (a, INV if a != INV else b),
        "REFUND": (None, a),
    }
    frm, to = sides[t]
    return t, frm, to, amount


@given(st.lists(ledger_event(), max_size=60))
def test_total_money_changes_only_by_income_refunds_and_expenses(
    events: list[tuple[str, uuid.UUID | None, uuid.UUID | None, int]],
) -> None:
    balances: dict[uuid.UUID, int] = defaultdict(int)
    for t, frm, to, amount in events:
        for account, delta in postings(t, frm, to, amount):
            balances[account] += delta
    income = sum(a for t, _, _, a in events if t == "INCOME")
    refunds = sum(a for t, _, _, a in events if t == "REFUND")
    expenses = sum(a for t, _, _, a in events if t == "EXPENSE")
    assert sum(balances.values()) == income + refunds - expenses


@given(ledger_event())
def test_transfers_and_investments_net_to_zero(
    event: tuple[str, uuid.UUID | None, uuid.UUID | None, int],
) -> None:
    t, frm, to, amount = event
    total = sum(delta for _, delta in postings(t, frm, to, amount))
    if t in ("TRANSFER", "INVESTMENT"):
        assert total == 0
    else:
        assert abs(total) == amount


@given(amounts)
def test_card_purchase_plus_bill_payment_leaves_the_card_at_zero(amount: int) -> None:
    card_balance = sum(d for _, d in postings("EXPENSE", CARD, None, amount))
    card_balance += sum(d for acc, d in postings("TRANSFER", BANK, CARD, amount) if acc == CARD)
    assert card_balance == 0
