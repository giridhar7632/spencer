"""Calendar months on the user's local dates. Pure; no database."""

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

MONTH_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"
_MONTH_RE = re.compile(MONTH_PATTERN)


@dataclass(frozen=True, order=True, slots=True)
class Month:
    year: int
    month: int

    @classmethod
    def parse(cls, value: str) -> "Month":
        if not _MONTH_RE.match(value):
            raise ValueError("month must look like 2026-08")
        year, month = value.split("-")
        return cls(int(year), int(month))

    @classmethod
    def of(cls, day: date) -> "Month":
        return cls(day.year, day.month)

    @property
    def start(self) -> date:
        return date(self.year, self.month, 1)

    @property
    def end(self) -> date:
        """Exclusive end: the first day of the next month."""
        return self.next().start

    @property
    def last_day(self) -> date:
        return self.end - timedelta(days=1)

    @property
    def days(self) -> int:
        return calendar.monthrange(self.year, self.month)[1]

    @property
    def name(self) -> str:
        return calendar.month_name[self.month]

    def next(self) -> "Month":
        return Month(self.year + 1, 1) if self.month == 12 else Month(self.year, self.month + 1)

    def previous(self) -> "Month":
        return Month(self.year - 1, 12) if self.month == 1 else Month(self.year, self.month - 1)

    def minus(self, months: int) -> "Month":
        index = self.year * 12 + (self.month - 1) - months
        return Month(index // 12, index % 12 + 1)

    def __str__(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"


def local_today(now: datetime, timezone: str) -> date:
    """The user's calendar date. Monthly figures follow it, not UTC."""
    return now.astimezone(ZoneInfo(timezone)).date()


def elapsed_days(month: Month, today: date) -> int:
    """Days of `month` that have started by `today` (0 for future months)."""
    if today < month.start:
        return 0
    if today >= month.end:
        return month.days
    return today.day
