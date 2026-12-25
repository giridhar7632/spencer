from datetime import date


def dates_are_ordered(start_on: date | None, end_on: date | None) -> bool:
    """Either date may be unknown (imported trips have neither); when both exist, end >= start."""
    return start_on is None or end_on is None or end_on >= start_on
