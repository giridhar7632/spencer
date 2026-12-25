"""Imports every module's models so Alembic autogenerate sees the full metadata.

Add a line here when a module gets models.
"""

from app.modules.accounts import models as accounts_models
from app.modules.categories import models as categories_models
from app.modules.imports import models as imports_models
from app.modules.income import models as income_models
from app.modules.transactions import models as transactions_models
from app.modules.trips import models as trips_models
from app.modules.users import models as users_models

__all__ = [
    "accounts_models",
    "categories_models",
    "imports_models",
    "income_models",
    "transactions_models",
    "trips_models",
    "users_models",
]
