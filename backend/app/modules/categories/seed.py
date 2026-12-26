"""Default categories (plan: the user's existing 13). Flat and Home are history-only.

Icon names are components in mobile/src/ui/icons.tsx; mobile/src/domain/seed.ts mirrors this list.
"""

from typing import NamedTuple


class SeedCategory(NamedTuple):
    name: str
    kind: str
    icon: str
    color: str
    is_active: bool = True


DEFAULT_CATEGORIES: tuple[SeedCategory, ...] = (
    SeedCategory("Food", "EXPENSE", "MugIcon", "#ff8d4d"),
    SeedCategory("Transport", "EXPENSE", "CompassIcon", "#a3c7fe"),
    SeedCategory("Shopping", "EXPENSE", "BasketIcon", "#fc87c6"),
    SeedCategory("Bills & Utilities", "EXPENSE", "LightningIcon", "#f7cd63"),
    SeedCategory("Health & Wellness", "EXPENSE", "ActivityIcon", "#ff7979"),
    SeedCategory("Education", "EXPENSE", "BookIcon", "#aae8e7"),
    SeedCategory("Entertainment", "EXPENSE", "JoystickIcon", "#b8eb6c"),
    SeedCategory("Travel", "EXPENSE", "LocationIcon", "#a3c7fe"),
    SeedCategory("Mom Home Loan", "EXPENSE", "HomeIcon", "#f7cd63"),
    SeedCategory("Dad Hospital", "EXPENSE", "HeartIcon", "#ff7979"),
    SeedCategory("Investment", "INVESTMENT", "TrendUpIcon", "#b8eb6c"),
    # From when the user lived separately: kept so history stays valid, hidden for new use.
    SeedCategory("Flat", "EXPENSE", "FolderIcon", "#aae8e7", is_active=False),
    SeedCategory("Home", "EXPENSE", "LampIcon", "#ff8d4d", is_active=False),
)
