"""Pure account rules. No database, no web framework."""

from collections.abc import Iterable

ACCOUNT_TYPES = ("BANK", "CREDIT_CARD", "CASH", "INVESTMENT", "OTHER")
PAYMENT_METHODS = ("UPI", "CARD", "CASH")

# Which account types a payment method may default to (plan: UPI -> bank, card -> credit card,
# cash -> cash wallet).
ALLOWED_ACCOUNT_TYPES: dict[str, frozenset[str]] = {
    "UPI": frozenset({"BANK"}),
    "CARD": frozenset({"CREDIT_CARD"}),
    "CASH": frozenset({"CASH"}),
}

# Money is stored as integer paise. +/- 100 billion rupees is far beyond any personal balance
# and keeps sums safely inside BIGINT.
MAX_OPENING_BALANCE_PAISE = 10_000_000_000_000


def type_allowed_for_method(payment_method: str, account_type: str) -> bool:
    return account_type in ALLOWED_ACCOUNT_TYPES.get(payment_method, frozenset())


def methods_broken_by_type(methods: Iterable[str], new_type: str) -> list[str]:
    """Payment methods whose default would point at an unsuitable account after a type change."""
    return [m for m in methods if not type_allowed_for_method(m, new_type)]
