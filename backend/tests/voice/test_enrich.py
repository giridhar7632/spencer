"""Post-validation of the model's answer (pure, no database)."""

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.modules.voice.enrich import (
    CategoryRef,
    Context,
    RecentTxn,
    default_method,
    enrich,
    similar,
    to_paise,
)
from app.modules.voice.schemas import ProposedTxn, VoiceExtraction

TODAY = date(2027, 3, 10)
FOOD = CategoryRef(uuid.uuid4(), "Food")
TRANSPORT = CategoryRef(uuid.uuid4(), "Transport")
BANK, CARD, CASH = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def ctx(**kw: Any) -> Context:
    base: dict[str, Any] = {
        "today": TODAY,
        "categories": [FOOD, TRANSPORT],
        "defaults": {"UPI": BANK, "CARD": CARD, "CASH": CASH},
    }
    return Context(**(base | kw))


def txn(**kw: Any) -> ProposedTxn:
    base: dict[str, Any] = {
        "type": "EXPENSE",
        "amount": Decimal("450"),
        "description": "Lunch",
        "category": "Food",
        "payment_method": None,
        "occurred_on": TODAY,
        "confidence": 0.9,
    }
    return ProposedTxn(**(base | kw))


def one(t: ProposedTxn, c: Context | None = None) -> Any:
    proposals, _ = enrich(VoiceExtraction(transactions=[t], unparsed_fragments=[]), c or ctx())
    assert len(proposals) == 1
    return proposals[0]


def test_paise_are_exact_and_capped_at_ten_lakh() -> None:
    assert to_paise(Decimal("450")) == 45_000
    assert to_paise(Decimal("99.50")) == 9_950
    assert to_paise(Decimal("1000000")) == 100_000_000
    assert to_paise(Decimal("1000000.01")) is None
    assert to_paise(Decimal("0")) is None
    assert to_paise(Decimal("1.005")) is None


def test_over_the_cap_becomes_an_unparsed_fragment() -> None:
    extraction = VoiceExtraction(
        transactions=[txn(amount=Decimal("5000000"), description="Flat")], unparsed_fragments=[]
    )
    proposals, unparsed = enrich(extraction, ctx())
    assert proposals == [] and unparsed == ["Flat ₹5000000"]


def test_category_matches_case_insensitively() -> None:
    p = one(txn(category="  food "))
    assert (p.category_id, p.category_name, p.flags) == (FOOD.id, "Food", ["method_inferred"])


def test_unknown_category_is_cleared_and_flagged() -> None:
    p = one(txn(category="Groceries"))
    assert p.category_id is None and "needs_category" in p.flags


def test_date_outside_the_window_becomes_today() -> None:
    assert one(txn(occurred_on=TODAY - timedelta(days=60))).flags == ["method_inferred"]
    for day in (TODAY - timedelta(days=61), TODAY + timedelta(days=1)):
        p = one(txn(occurred_on=day))
        assert p.occurred_on == TODAY and "date_adjusted" in p.flags


def test_missing_method_uses_last_used_then_the_first_default() -> None:
    assert default_method(ctx(last_method="CASH")) == "CASH"
    assert default_method(ctx()) == "UPI"
    assert default_method(ctx(defaults={"CARD": CARD})) == "CARD"
    assert default_method(ctx(defaults={})) == "UPI"
    p = one(txn(), ctx(last_method="CASH"))
    assert (p.payment_method, p.account_id) == ("CASH", CASH)


def test_spoken_method_is_kept_and_picks_its_account() -> None:
    p = one(txn(payment_method="CARD"), ctx(last_method="CASH"))
    assert (p.payment_method, p.account_id, p.flags) == ("CARD", CARD, [])


def test_income_lands_in_the_upi_account_without_a_category() -> None:
    p = one(txn(type="INCOME", description="Salary", category="Food", payment_method="CASH"))
    assert (p.category_id, p.payment_method, p.account_id, p.flags) == (None, None, BANK, [])


def test_duplicate_hint_needs_same_amount_similar_text_and_last_two_days() -> None:
    dup = RecentTxn(uuid.uuid4(), "EXPENSE", 45_000, "Lunch at office", TODAY - timedelta(days=2))
    p = one(txn(), ctx(recent=[dup]))
    assert p.duplicate_of == dup.id and "possible_duplicate" in p.flags
    others = [
        RecentTxn(uuid.uuid4(), "EXPENSE", 45_000, "Lunch", TODAY - timedelta(days=3)),
        RecentTxn(uuid.uuid4(), "EXPENSE", 45_100, "Lunch", TODAY),
        RecentTxn(uuid.uuid4(), "EXPENSE", 45_000, "Petrol", TODAY),
        RecentTxn(uuid.uuid4(), "INCOME", 45_000, "Lunch", TODAY),
    ]
    assert one(txn(), ctx(recent=others)).duplicate_of is None


def test_similar_descriptions() -> None:
    assert similar("Lunch", "lunch")
    assert similar("Auto", "Auto to office")
    assert similar("Groceries", "Grocerys")
    assert not similar("Lunch", "Dinner")
    assert not similar("", "Lunch")


def test_refund_finds_the_expense_it_returns() -> None:
    shoes = RecentTxn(uuid.uuid4(), "EXPENSE", 200_000, "Shoes", TODAY - timedelta(days=5), FOOD.id)
    p = one(
        txn(type="REFUND", amount=Decimal("2000"), description="Shoes refund", category=None),
        ctx(recent=[shoes]),
    )
    assert (p.refund_of_transaction_id, p.category_id) == (shoes.id, FOOD.id)
    lonely = one(txn(type="REFUND", description="Refund", category=None))
    assert lonely.refund_of_transaction_id is None and "needs_refund_target" in lonely.flags


def test_blank_description_falls_back_to_the_category() -> None:
    assert one(txn(description="  ")).description == "Food"


def test_a_long_note_keeps_fifty_cards_and_says_how_many_were_left() -> None:
    many = VoiceExtraction(
        transactions=[txn(description=f"Item {i}") for i in range(53)], unparsed_fragments=[]
    )
    proposals, unparsed = enrich(many, ctx())
    assert len(proposals) == 50
    assert unparsed == ["3 more entries in this note. Add them in another note."]
    assert (
        len(enrich(VoiceExtraction(transactions=[txn()] * 44, unparsed_fragments=[]), ctx())[0])
        == 44
    )
