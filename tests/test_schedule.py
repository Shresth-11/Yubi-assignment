"""Schedule generation: month rolls, stubs and business-day adjustment."""

from datetime import date

import pytest

from bondengine.dates import BusinessDayConvention as BDC, Calendar, add_months
from bondengine.daycount import DayCount
from bondengine.errors import BondInputError
from bondengine.instrument import Bond
from bondengine.schedule import build_schedule

D = date


def bond(**kw):
    base = dict(coupon_rate=0.06, issue_date=D(2024, 3, 15), maturity_date=D(2029, 3, 15), frequency=2)
    base.update(kw)
    return Bond(**base)


def test_add_months_clamps_and_keeps_month_end():
    assert add_months(D(2024, 1, 31), 1) == D(2024, 2, 29)
    assert add_months(D(2023, 1, 31), 1) == D(2023, 2, 28)
    assert add_months(D(2024, 2, 29), 6, end_of_month=True) == D(2024, 8, 31)
    assert add_months(D(2024, 2, 29), 6, end_of_month=False) == D(2024, 8, 29)
    assert add_months(D(2024, 3, 15), -27) == D(2021, 12, 15)


def test_regular_schedule_has_one_period_per_coupon():
    periods = build_schedule(bond())
    assert len(periods) == 10
    assert periods[0].start == D(2024, 3, 15)
    assert periods[-1].end == D(2029, 3, 15)
    assert all(p.units == 1.0 and p.is_regular for p in periods)
    assert all(a.end == b.start for a, b in zip(periods, periods[1:]))


def test_end_of_month_rule_follows_maturity():
    # Maturity on 31 Aug: every coupon lands on a month end, 29 Feb included.
    periods = build_schedule(bond(issue_date=D(2025, 8, 31), maturity_date=D(2030, 8, 31)))
    ends = {p.end for p in periods}
    assert D(2028, 2, 29) in ends and D(2029, 2, 28) in ends
    assert all(p.end.day in (28, 29, 31) for p in periods)


def test_end_of_month_off_keeps_the_day_number():
    on = build_schedule(bond(issue_date=D(2025, 4, 30), maturity_date=D(2027, 4, 30), frequency=4))
    off = build_schedule(bond(issue_date=D(2025, 4, 30), maturity_date=D(2027, 4, 30), frequency=4, end_of_month=False))
    assert D(2026, 1, 31) in {p.end for p in on}
    assert D(2026, 1, 30) in {p.end for p in off}


def test_short_first_stub_is_measured_against_its_notional_period():
    # Issue 10 Jan 2024, maturity cycle 15 Mar / 15 Sep.
    periods = build_schedule(bond(issue_date=D(2024, 1, 10), maturity_date=D(2026, 3, 15),
                                  day_count=DayCount.ACT_ACT_ICMA))
    first = periods[0]
    assert first.start == D(2024, 1, 10) and first.end == D(2024, 3, 15)
    assert first.bounds == (D(2023, 9, 15), D(2024, 3, 15))
    assert first.units == pytest.approx(65 / 182, abs=1e-15)
    assert not first.is_regular


def test_long_first_coupon_spans_two_notional_periods():
    b = bond(issue_date=D(2024, 1, 10), first_coupon_date=D(2024, 9, 15),
             maturity_date=D(2026, 3, 15), day_count=DayCount.ACT_ACT_ICMA)
    first = build_schedule(b)[0]
    assert first.bounds == (D(2023, 9, 15), D(2024, 3, 15), D(2024, 9, 15))
    assert first.units == pytest.approx(65 / 182 + 1.0, abs=1e-15)


def test_first_coupon_off_cycle_is_rejected():
    with pytest.raises(BondInputError) as err:
        build_schedule(bond(issue_date=D(2024, 1, 10), first_coupon_date=D(2024, 9, 14)))
    assert err.value.field == "first_coupon_date"


def test_issue_on_cycle_gives_a_regular_first_period():
    periods = build_schedule(bond(issue_date=D(2024, 9, 15), maturity_date=D(2026, 3, 15)))
    assert periods[0].is_regular and periods[0].units == 1.0


def test_payment_dates_roll_but_accrual_dates_do_not():
    # 15 Mar 2025 is a Saturday.
    b = bond(business_day_convention=BDC.FOLLOWING)
    p = next(p for p in build_schedule(b) if p.end == D(2025, 3, 15))
    assert p.payment_date == D(2025, 3, 17)
    assert p.units == 1.0


def test_modified_following_stays_in_the_month():
    # 31 Aug 2025 is a Sunday; following would be 1 Sep.
    b = bond(issue_date=D(2025, 2, 28), maturity_date=D(2027, 8, 31),
             business_day_convention=BDC.MODIFIED_FOLLOWING)
    p = next(p for p in build_schedule(b) if p.end == D(2025, 8, 31))
    assert p.payment_date == D(2025, 8, 29)


def test_holidays_are_skipped():
    cal = Calendar(holidays=frozenset({D(2025, 9, 15), D(2025, 9, 16)}))
    p = next(p for p in build_schedule(bond(calendar=cal)) if p.end == D(2025, 9, 15))
    assert p.payment_date == D(2025, 9, 17)


def test_calendar_business_day_arithmetic():
    cal = Calendar(holidays=frozenset({D(2026, 12, 25)}))
    assert cal.add_business_days(D(2026, 12, 24), 1) == D(2026, 12, 28)  # Fri holiday, weekend
    assert cal.add_business_days(D(2026, 12, 28), -1) == D(2026, 12, 24)
    assert cal.adjust(D(2026, 12, 26), BDC.PRECEDING) == D(2026, 12, 24)
    assert cal.adjust(D(2026, 8, 1), BDC.MODIFIED_PRECEDING) == D(2026, 8, 3)
