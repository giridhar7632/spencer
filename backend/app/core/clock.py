from datetime import UTC, datetime


def utcnow() -> datetime:
    """Single seam for 'now' so tests can pin time by patching this function."""
    return datetime.now(UTC)
