"""Imports every module's models so Alembic autogenerate sees the full metadata.

Add a line here when a module gets models.
"""

from app.modules.users import models as users_models

__all__ = ["users_models"]
