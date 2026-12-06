"""Day-count conventions.

Two questions are answered here:

``day_count_days(conv, d1, d2)``
    How many days lie between two dates *under this convention*. Actual
    conventions count calendar days; the 30/360 family counts 30-day months.
    Used to measure what fraction of a coupon period has elapsed.

``year_fraction(conv, d1, d2, ...)``
    The accrual fraction of a year. ACT/ACT ICMA is defined relative to a
    coupon (reference) period, so it needs the period bounds and frequency.

References: ISDA 2006 Definitions s.4.16 and the ISDA memo "EMU and Market
Conventions" (Act/Act examples are reproduced in tests/test_daycount.py).
"""

from __future__ import annotations

from datetime import date
from enum import Enum

from .dates import days_in_month, is_leap_year
from .errors import BondInputError


class DayCount(str, Enum):
    ACT_365F = "act_365f"
    ACT_360 = "act_360"
    ACT_ACT_ISDA = "act_act_isda"
    ACT_ACT_ICMA = "act_act_icma"
    THIRTY_360_US = "30_360_us"  # SIA / Excel basis 0, with the February rule
    THIRTY_360_BOND_BASIS = "30_360_bond_basis"  # ISDA 4.16(f)
    THIRTY_E_360 = "30e_360"  # ISDA 4.16(g), Eurobond basis

    @property
    def is_thirty_360(self) -> bool:
        return _is_thirty(self)

    @property
    def label(self) -> str:
        return _LABELS[self]


_LABELS = {
    DayCount.ACT_365F: "ACT/365 Fixed",
    DayCount.ACT_360: "ACT/360",
    DayCount.ACT_ACT_ISDA: "ACT/ACT ISDA",
    DayCount.ACT_ACT_ICMA: "ACT/ACT ICMA",
    DayCount.THIRTY_360_US: "30/360 US",
    DayCount.THIRTY_360_BOND_BASIS: "30/360 Bond Basis",
    DayCount.THIRTY_E_360: "30E/360",
}

_ALIASES = {
    "act/365": DayCount.ACT_365F,
    "act/365f": DayCount.ACT_365F,
    "act/365 fixed": DayCount.ACT_365F,
    "actual/365": DayCount.ACT_365F,
    "act/360": DayCount.ACT_360,
    "actual/360": DayCount.ACT_360,
    "act/act": DayCount.ACT_ACT_ICMA,
    "act/act icma": DayCount.ACT_ACT_ICMA,
    "actual/actual": DayCount.ACT_ACT_ICMA,
    "act/act isda": DayCount.ACT_ACT_ISDA,
    "30/360": DayCount.THIRTY_360_US,
    "30/360 us": DayCount.THIRTY_360_US,
    "30/360 bond basis": DayCount.THIRTY_360_BOND_BASIS,
    "30e/360": DayCount.THIRTY_E_360,
}


def _is_thirty(conv: DayCount) -> bool:
    # Identity checks: this sits on the hottest path in schedule building.
    return (
        conv is DayCount.THIRTY_360_US
        or conv is DayCount.THIRTY_360_BOND_BASIS
        or conv is DayCount.THIRTY_E_360
    )


def parse_day_count(value: str | DayCount) -> DayCount:
    if isinstance(value, DayCount):
        return value
    key = str(value).strip().lower()
    try:
        return DayCount(key)
    except ValueError:
        pass
    if key in _ALIASES:
        return _ALIASES[key]
    raise BondInputError(f"Unknown day count '{value}'.", field="day_count")


def _is_last_of_feb(d: date) -> bool:
    return d.month == 2 and d.day == days_in_month(d.year, 2)


def _thirty_360_days(conv: DayCount, d1: date, d2: date) -> int:
    y1, m1, dd1 = d1.year, d1.month, d1.day
    y2, m2, dd2 = d2.year, d2.month, d2.day

    if conv is DayCount.THIRTY_360_US:
        if _is_last_of_feb(d1) and _is_last_of_feb(d2):
            dd2 = 30
        if _is_last_of_feb(d1):
            dd1 = 30
        if dd2 == 31 and dd1 >= 30:
            dd2 = 30
        if dd1 == 31:
            dd1 = 30
    elif conv is DayCount.THIRTY_360_BOND_BASIS:
        dd1 = min(dd1, 30)
        if dd2 == 31 and dd1 == 30:
            dd2 = 30
    elif conv is DayCount.THIRTY_E_360:
        dd1 = min(dd1, 30)
        dd2 = min(dd2, 30)
    else:  # pragma: no cover - guarded by callers
        raise ValueError(conv)

    return 360 * (y2 - y1) + 30 * (m2 - m1) + (dd2 - dd1)


def day_count_days(conv: DayCount, d1: date, d2: date) -> int:
    """Days from ``d1`` to ``d2`` as the convention counts them."""
    if _is_thirty(conv):
        return _thirty_360_days(conv, d1, d2)
    return (d2 - d1).days


def _act_act_isda(d1: date, d2: date) -> float:
    if d1 == d2:
        return 0.0
    sign = 1.0
    if d2 < d1:
        d1, d2, sign = d2, d1, -1.0
    total = 0.0
    year = d1.year
    start = d1
    while year <= d2.year:
        year_end = date(year + 1, 1, 1)
        end = min(year_end, d2)
        basis = 366 if is_leap_year(year) else 365
        total += (end - start).days / basis
        start = end
        year += 1
    return sign * total


def year_fraction(
    conv: DayCount,
    d1: date,
    d2: date,
    *,
    ref_start: date | None = None,
    ref_end: date | None = None,
    frequency: int | None = None,
) -> float:
    """Accrual fraction of a year between ``d1`` and ``d2``.

    For ACT/ACT ICMA, ``d1``..``d2`` must lie inside one regular reference
    period [ref_start, ref_end]; the schedule layer splits irregular periods
    into notional regular ones before calling this.
    """
    if conv is DayCount.ACT_365F:
        return (d2 - d1).days / 365.0
    if conv is DayCount.ACT_360:
        return (d2 - d1).days / 360.0
    if conv is DayCount.ACT_ACT_ISDA:
        return _act_act_isda(d1, d2)
    if conv is DayCount.ACT_ACT_ICMA:
        if ref_start is None or ref_end is None or not frequency:
            raise BondInputError("ACT/ACT ICMA needs a reference period and frequency.")
        return (d2 - d1).days / (frequency * (ref_end - ref_start).days)
    return _thirty_360_days(conv, d1, d2) / 360.0
