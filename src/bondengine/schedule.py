"""Coupon schedule generation.

Dates are rolled *backward from maturity*, each one computed directly from the
maturity date (maturity - k x period) rather than from the previous date, so a
31st never decays into a 30th and then a 28th along the way.

Each period carries its *notional* regular-period boundaries. A regular period
has exactly two (its own start and end). A first-period stub has the boundaries
of the regular periods it would have overlapped, which is what ACT/ACT ICMA and
the street-convention yield need to measure "how many periods" a stub is.
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from typing import NamedTuple

from .dates import add_months, is_end_of_month
from .daycount import DayCount, day_count_days
from .errors import BondInputError
from .instrument import Bond


class Period(NamedTuple):
    start: date  # accrual start, unadjusted
    end: date  # accrual end = coupon date, unadjusted
    payment_date: date  # end adjusted for business days
    bounds: tuple[date, ...]  # notional regular periods covering [start, end]
    units: float  # length measured in regular periods (1.0 when regular)

    @property
    def is_regular(self) -> bool:
        return len(self.bounds) == 2 and self.bounds[0] == self.start


def period_units(conv: DayCount, bounds: tuple[date, ...], a: date, b: date) -> float:
    """Length of [a, b] in regular-period units, using the notional bounds."""
    total = 0.0
    for lo, hi in zip(bounds, bounds[1:]):
        s = a if a > lo else lo
        e = b if b < hi else hi
        if e > s:
            total += day_count_days(conv, s, e) / day_count_days(conv, lo, hi)
    return total


@lru_cache(maxsize=131_072)
def build_schedule(bond: Bond) -> tuple[Period, ...]:
    months = bond.months_per_period
    maturity = bond.maturity_date
    issue = bond.issue_date
    first_coupon = bond.first_coupon_date
    eom = bond.end_of_month and is_end_of_month(maturity)

    def roll(k: int) -> date:
        return add_months(maturity, -k * months, eom)

    # Coupon dates newest first: roll(0) = maturity, roll(1), ... down to the
    # first coupon. ``d`` ends as the first rolled date before that.
    coupon_dates = [maturity]
    floor = first_coupon if first_coupon is not None else issue
    while True:
        d = roll(len(coupon_dates))
        if d < floor or (first_coupon is None and d == issue):
            break
        coupon_dates.append(d)
    if first_coupon is not None and coupon_dates[-1] != first_coupon:
        raise BondInputError("First coupon date is not on the maturity date's coupon cycle.", "first_coupon_date")

    # Notional regular periods covering the first period: keep rolling back
    # until we reach or pass the issue date. If issue sits on the cycle the
    # first period is regular; otherwise it is a short or long stub.
    notional = [d]
    while notional[-1] > issue:
        notional.append(roll(len(coupon_dates) + len(notional)))
    first_bounds = tuple(reversed(notional)) + (coupon_dates[-1],)

    adjust = bond.calendar.adjust
    bdc = bond.business_day_convention
    conv = bond.day_count

    periods: list[Period] = []
    start = issue
    for end in reversed(coupon_dates):
        if not periods and first_bounds != (start, end):
            bounds, units = first_bounds, period_units(conv, first_bounds, start, end)
        else:
            bounds, units = (start, end), 1.0
        periods.append(Period(start, end, adjust(end, bdc), bounds, units))
        start = end
    return tuple(periods)
