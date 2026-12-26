"""Recurrence math (plan section 14). Pure functions; mirrored by mobile/src/domain/recurrence.ts
and checked against the same shared fixtures (shared/fixtures/recurrence).

Monthly rules keep a `day_of_month` anchor and clamp it to each month's length: day 31 gives
Jan 31, Feb 28 (29 in a leap year), Mar 31. Each date comes from the anchor, never from the
previous date, so a rule never drifts to the 28th.

Occurrence ids are uuid5(NAMESPACE, "<rule id>:<YYYY-MM-DD>"), so the phone and the server create
the same id for the same occurrence and a second creation is a no-op.
"""

import calendar
import uuid
from dataclasses import dataclass
from datetime import date, timedelta

# Fixed forever: changing it would give existing occurrences new ids and duplicate them.
OCCURRENCE_NAMESPACE = uuid.UUID("ef5eacaf-edb0-567e-8134-aac55f73cf2e")

# A rule left alone for years must not create thousands of rows in one go. Daily rules beyond
# this keep the most recent occurrences.
CATCH_UP_CAP = 400

FREQUENCIES = ("DAILY", "MONTHLY")


@dataclass(frozen=True, slots=True)
class Schedule:
    frequency: str  # DAILY | MONTHLY
    start_on: date
    day_of_month: int | None = None  # required for MONTHLY, 1-31
    end_on: date | None = None


def occurrence_id(rule_id: uuid.UUID, on: date) -> uuid.UUID:
    return uuid.uuid5(OCCURRENCE_NAMESPACE, f"{rule_id}:{on.isoformat()}")


def _monthly_date(year: int, month: int, anchor: int) -> date:
    return date(year, month, min(anchor, calendar.monthrange(year, month)[1]))


def _anchor(schedule: Schedule) -> int:
    if schedule.day_of_month is None or not 1 <= schedule.day_of_month <= 31:
        raise ValueError("a monthly schedule needs day_of_month between 1 and 31")
    return schedule.day_of_month


def next_occurrence(schedule: Schedule, after: date) -> date:
    """The first occurrence strictly after `after`, never before `start_on`.

    It may lie past `end_on`; callers that generate occurrences check `end_on` themselves.
    """
    floor = max(after + timedelta(days=1), schedule.start_on)
    if schedule.frequency == "DAILY":
        return floor
    if schedule.frequency != "MONTHLY":
        raise ValueError(f"unknown frequency {schedule.frequency!r}")
    anchor = _anchor(schedule)
    candidate = _monthly_date(floor.year, floor.month, anchor)
    if candidate >= floor:
        return candidate
    year, month = (floor.year + 1, 1) if floor.month == 12 else (floor.year, floor.month + 1)
    return _monthly_date(year, month, anchor)


def first_on_or_after(schedule: Schedule, on: date) -> date:
    return next_occurrence(schedule, on - timedelta(days=1))


def occurrences(
    schedule: Schedule, from_on: date, to_on: date, cap: int = CATCH_UP_CAP
) -> list[date]:
    """Every occurrence in [from_on, to_on] within the rule's start/end, oldest first.

    More than `cap` keeps the latest `cap` (the oldest are dropped, not the recent ones).
    """
    last = min(to_on, schedule.end_on) if schedule.end_on else to_on
    found: list[date] = []
    day = first_on_or_after(schedule, from_on)
    while day <= last:
        found.append(day)
        day = next_occurrence(schedule, day)
    return found[-cap:] if cap > 0 else []
