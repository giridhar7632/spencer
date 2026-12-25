"""Default categories (plan: the user's existing 13). Flat and Home are history-only."""

from typing import NamedTuple


class SeedCategory(NamedTuple):
    name: str
    kind: str
    icon: str
    color: str
    is_active: bool = True


DEFAULT_CATEGORIES: tuple[SeedCategory, ...] = (
    SeedCategory("Food", "EXPENSE", "utensils", "#F97316"),
    SeedCategory("Transport", "EXPENSE", "car", "#0EA5E9"),
    SeedCategory("Shopping", "EXPENSE", "shopping-bag", "#EC4899"),
    SeedCategory("Bills & Utilities", "EXPENSE", "receipt", "#64748B"),
    SeedCategory("Health & Wellness", "EXPENSE", "heart-pulse", "#EF4444"),
    SeedCategory("Education", "EXPENSE", "graduation-cap", "#8B5CF6"),
    SeedCategory("Entertainment", "EXPENSE", "clapperboard", "#F59E0B"),
    SeedCategory("Travel", "EXPENSE", "plane", "#14B8A6"),
    SeedCategory("Mom Home Loan", "EXPENSE", "landmark", "#A16207"),
    SeedCategory("Dad Hospital", "EXPENSE", "hospital", "#DC2626"),
    SeedCategory("Investment", "INVESTMENT", "trending-up", "#16A34A"),
    # From when the user lived separately: kept so history stays valid, hidden for new use.
    SeedCategory("Flat", "EXPENSE", "building", "#78716C", is_active=False),
    SeedCategory("Home", "EXPENSE", "home", "#78716C", is_active=False),
)
