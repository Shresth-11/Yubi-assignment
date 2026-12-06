"""Calendar arithmetic: month rolls, business-day calendars and adjustments.

Dates are plain ``datetime.date`` objects. Nothing here reads the system clock,
so results never depend on when the engine runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import Enum


class BusinessDayConvention(str, Enum):
    UNADJUSTED = "unadjusted"
    FOLLOWING = "following"
    MODIFIED_FOLLOWING = "modified_following"
    PRECEDING = "preceding"
    MODIFIED_PRECEDING = "modified_preceding"


_DAYS_IN_MONTH = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def is_leap_year(year: int) -> bool:
    return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)


def days_in_month(year: int, month: int) -> int:
    if month == 2 and is_leap_year(year):
        return 29
    return _DAYS_IN_MONTH[month - 1]


def is_end_of_month(d: date) -> bool:
    return d.day == days_in_month(d.year, d.month)


def add_months(d: date, months: int, end_of_month: bool = False) -> date:
    """Shift ``d`` by whole months.

    The day is clamped to the target month's length (31 Jan + 1M = 28/29 Feb).
    With ``end_of_month`` and ``d`` on a month end, the result is also a month
    end (28 Feb + 6M = 31 Aug), which is the EOM rule used by bond schedules.
    """
    total = d.year * 12 + (d.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    last = days_in_month(year, month)
    if end_of_month and is_end_of_month(d):
        return date(year, month, last)
    return date(year, month, min(d.day, last))


@dataclass(frozen=True)
class Calendar:
    """Weekend days plus an explicit holiday list.

    Holiday lists are data, not code: the engine ships no hard-coded exchange
    calendar, the caller passes the dates their market observes.
    """

    holidays: frozenset[date] = field(default_factory=frozenset)
    weekend: frozenset[int] = frozenset({5, 6})  # Saturday, Sunday

    def is_business_day(self, d: date) -> bool:
        return d.weekday() not in self.weekend and d not in self.holidays

    def _roll(self, d: date, step: int) -> date:
        while not self.is_business_day(d):
            d += timedelta(days=step)
        return d

    def adjust(self, d: date, convention: BusinessDayConvention) -> date:
        if convention is BusinessDayConvention.UNADJUSTED or self.is_business_day(d):
            return d
        if convention is BusinessDayConvention.FOLLOWING:
            return self._roll(d, 1)
        if convention is BusinessDayConvention.PRECEDING:
            return self._roll(d, -1)
        if convention is BusinessDayConvention.MODIFIED_FOLLOWING:
            rolled = self._roll(d, 1)
            return rolled if rolled.month == d.month else self._roll(d, -1)
        if convention is BusinessDayConvention.MODIFIED_PRECEDING:
            rolled = self._roll(d, -1)
            return rolled if rolled.month == d.month else self._roll(d, 1)
        raise ValueError(f"unknown business day convention {convention!r}")

    def add_business_days(self, d: date, n: int) -> date:
        step = 1 if n >= 0 else -1
        remaining = abs(n)
        while remaining:
            d += timedelta(days=step)
            if self.is_business_day(d):
                remaining -= 1
        return d


WEEKENDS_ONLY = Calendar()
