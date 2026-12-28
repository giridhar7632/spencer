"""Deterministic checks on the model's answer. Pure: no database, so it is unit-tested directly.

The model's output is never trusted. Every proposal is re-checked here before the phone sees it:
amount range and exact paise, category against the user's own list, date window, payment
method and account, plus a duplicate hint. Nothing is saved: the user approves each card.
"""

import re
import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from difflib import SequenceMatcher

from app.modules.voice.schemas import ProposalFlag, ProposedTxn, VoiceExtraction, VoiceProposal

MAX_AMOUNT = Decimal("1000000")  # ₹10,00,000
DATE_WINDOW_DAYS = 60
DUPLICATE_WINDOW_DAYS = 2
MAX_PROPOSALS = 50  # cards one note can produce; the rest are named as left out
METHODS = ("UPI", "CARD", "CASH")


@dataclass(frozen=True)
class CategoryRef:
    id: uuid.UUID
    name: str


@dataclass(frozen=True)
class RecentTxn:
    id: uuid.UUID
    type: str
    amount_paise: int
    description: str
    occurred_on: date
    category_id: uuid.UUID | None = None


@dataclass(frozen=True)
class Context:
    today: date
    categories: list[CategoryRef]  # active expense categories
    defaults: dict[str, uuid.UUID]  # payment method -> account
    last_method: str | None = None
    recent: list[RecentTxn] = field(default_factory=list)  # newest first, last 60 days


def to_paise(amount: Decimal) -> int | None:
    """Exact rupees -> paise, or None when out of range or finer than a paisa."""
    if not (Decimal(0) < amount <= MAX_AMOUNT):
        return None
    paise = amount * 100
    if paise != paise.to_integral_value():
        return None
    return int(paise)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def similar(a: str, b: str) -> bool:
    """Same words, one set inside the other ("Lunch" vs "Lunch at office"), or close spelling."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return False
    sa, sb = set(wa), set(wb)
    if sa <= sb or sb <= sa:
        return True
    return SequenceMatcher(None, " ".join(wa), " ".join(wb)).ratio() >= 0.75


def default_method(ctx: Context) -> str:
    if ctx.last_method in METHODS:
        return ctx.last_method
    return next((m for m in METHODS if m in ctx.defaults), "UPI")


def _category(name: str | None, ctx: Context) -> CategoryRef | None:
    if not name:
        return None
    wanted = name.strip().casefold()
    return next((c for c in ctx.categories if c.name.casefold() == wanted), None)


def _proposal(txn: ProposedTxn, paise: int, ctx: Context) -> VoiceProposal:
    flags: list[ProposalFlag] = []
    occurred_on = txn.occurred_on
    if not (ctx.today - timedelta(days=DATE_WINDOW_DAYS) <= occurred_on <= ctx.today):
        occurred_on = ctx.today
        flags.append("date_adjusted")

    category = None
    method: str | None = None
    account: uuid.UUID | None = None
    refund_of: uuid.UUID | None = None
    if txn.type == "INCOME":
        account = ctx.defaults.get("UPI")  # salary and transfers land in the bank
    else:
        category = _category(txn.category, ctx)
        method = txn.payment_method
        if method is None:
            method = default_method(ctx)
            flags.append("method_inferred")
        account = ctx.defaults.get(method)

    if txn.type == "EXPENSE" and category is None:
        flags.append("needs_category")
    if txn.type == "REFUND":
        original = next(
            (
                r
                for r in ctx.recent
                if r.type == "EXPENSE"
                and r.amount_paise >= paise
                and r.occurred_on <= occurred_on
                and similar(r.description, txn.description)
            ),
            None,
        )
        if original is None:
            flags.append("needs_refund_target")
        else:
            refund_of = original.id
            category = category or next(
                (c for c in ctx.categories if c.id == original.category_id), None
            )

    since = ctx.today - timedelta(days=DUPLICATE_WINDOW_DAYS)
    duplicate = next(
        (
            r
            for r in ctx.recent
            if r.type == txn.type
            and r.amount_paise == paise
            and r.occurred_on >= since
            and similar(r.description, txn.description)
        ),
        None,
    )
    if duplicate is not None:
        flags.append("possible_duplicate")

    return VoiceProposal(
        type=txn.type,
        amount_paise=paise,
        description=txn.description.strip() or (category.name if category else txn.type.title()),
        category_id=category.id if category else None,
        category_name=category.name if category else None,
        payment_method=method,
        account_id=account,
        occurred_on=occurred_on,
        confidence=round(txn.confidence, 2),
        refund_of_transaction_id=refund_of,
        duplicate_of=duplicate.id if duplicate else None,
        flags=flags,
    )


def enrich(extraction: VoiceExtraction, ctx: Context) -> tuple[list[VoiceProposal], list[str]]:
    """Proposals the phone can show, plus the fragments it should mention but can't propose."""
    proposals: list[VoiceProposal] = []
    unparsed = [f.strip() for f in extraction.unparsed_fragments if f.strip()]
    kept = extraction.transactions[:MAX_PROPOSALS]
    left = len(extraction.transactions) - len(kept)
    for txn in kept:
        paise = to_paise(txn.amount)
        if paise is None:
            unparsed.append(f"{txn.description.strip() or txn.type.title()} ₹{txn.amount}")
            continue
        proposals.append(_proposal(txn, paise, ctx))
    notes = unparsed[:10]
    if left > 0:
        noun = "entry" if left == 1 else "entries"
        notes.append(f"{left} more {noun} in this note. Add them in another note.")
    return proposals, notes
