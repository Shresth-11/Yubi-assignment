"""Price, yield, accrued interest and risk: external oracles and invariants."""

import math
import random
from datetime import date, timedelta

import pytest

from bondengine.daycount import DayCount
from bondengine.errors import BondInputError, SolverError
from bondengine.instrument import Bond, CouponBasis
from bondengine.pricing import (
    analytics_at_yield,
    analytics_from_clean,
    clean_from_yield,
    dirty_from_yield,
    settle,
    yield_from_dirty,
)

D = date
ALL_DAY_COUNTS = list(DayCount)


# --------------------------------------------------------------------------- external oracles

def test_matches_excel_price_documentation_example():
    # Microsoft Excel PRICE() docs: settle 15-Feb-2008, maturity 15-Nov-2017,
    # 5.75 %, yield 6.5 %, redemption 100, semi-annual, basis 0 -> 94.63436162
    b = Bond(0.0575, D(2007, 11, 15), D(2017, 11, 15), 2, DayCount.THIRTY_360_US)
    assert clean_from_yield(settle(b, D(2008, 2, 15)), 0.065) == pytest.approx(94.63436162, abs=5e-9)


def test_matches_excel_yield_documentation_example():
    # Microsoft Excel YIELD() docs: settle 15-Feb-2008, maturity 15-Nov-2016,
    # 5.75 %, price 95.04287, semi-annual, basis 0 -> 6.5 %. The quoted price
    # is rounded to 5 decimals (+-5e-6), worth about +-1e-8 of yield here.
    b = Bond(0.0575, D(2006, 11, 15), D(2016, 11, 15), 2, DayCount.THIRTY_360_US)
    sb = settle(b, D(2008, 2, 15))
    y, _ = yield_from_dirty(sb, 95.04287 + sb.accrued)
    assert y == pytest.approx(0.065, abs=1e-8)


# --------------------------------------------------------------------------- closed forms

@pytest.mark.parametrize("dc", ALL_DAY_COUNTS)
@pytest.mark.parametrize("freq", [1, 2, 4, 12])
def test_par_bond_prices_at_par_on_a_coupon_date(dc, freq):
    b = Bond(0.0725, D(2024, 6, 10), D(2034, 6, 10), freq, dc)
    sb = settle(b, D(2026, 6, 10))
    assert sb.accrued == 0.0
    assert clean_from_yield(sb, 0.0725) == pytest.approx(100.0, abs=1e-10)


@pytest.mark.parametrize("y", [-0.02, 0.0, 0.031, 0.09, 0.4])
def test_matches_annuity_closed_form_on_a_coupon_date(y):
    c, f, n = 0.08, 2, 14
    b = Bond(c, D(2020, 3, 1), D(2033, 3, 1), f, DayCount.THIRTY_360_US)
    sb = settle(b, D(2026, 3, 1))
    assert len(sb.amounts) == n
    r = y / f
    v = (1 + r) ** -n
    annuity = n if r == 0 else (1 - v) / r
    expected = 100 * c / f * annuity + 100 * v
    assert dirty_from_yield(sb, y) == pytest.approx(expected, rel=1e-13)


def test_zero_coupon_price_and_duration():
    b = Bond(0.0, D(2025, 1, 15), D(2035, 1, 15), 1, DayCount.ACT_ACT_ICMA)
    sb = settle(b, D(2026, 1, 15))
    a = analytics_at_yield(sb, 0.07)
    assert len(sb.amounts) == 1 and sb.accrued == 0.0
    assert a.dirty == pytest.approx(100 / 1.07**9, rel=1e-14)
    assert a.macaulay_duration == pytest.approx(9.0, abs=1e-12)


# --------------------------------------------------------------------------- invariants

def random_bond(rng: random.Random) -> tuple[Bond, date]:
    issue = D(2015, 1, 1) + timedelta(days=rng.randint(0, 3650))
    years = rng.choice([1, 2, 5, 10, 30])
    maturity = D(issue.year + years, issue.month, min(issue.day, 28))
    b = Bond(
        coupon_rate=rng.choice([0.0, 0.01, 0.0475, 0.0899, 0.15]),
        issue_date=issue,
        maturity_date=maturity,
        frequency=rng.choice([1, 2, 4, 12]),
        day_count=rng.choice(ALL_DAY_COUNTS),
        coupon_basis=rng.choice(list(CouponBasis)),
        ex_coupon_days=rng.choice([0, 0, 10]),
    )
    span = (maturity - issue).days
    return b, issue + timedelta(days=rng.randint(0, span - 1))


@pytest.mark.parametrize("seed", range(40))
def test_yield_price_round_trip_and_identities(seed):
    rng = random.Random(seed)
    b, s = random_bond(rng)
    sb = settle(b, s)
    for y in (-0.03, 0.0, 0.015, 0.0712, 0.25, 1.5):
        a = analytics_at_yield(sb, y)
        assert a.dirty == pytest.approx(a.clean + a.accrued, abs=1e-12)
        back = analytics_from_clean(sb, a.clean)
        assert back.yield_ == pytest.approx(y, abs=1e-11)
        assert back.clean == pytest.approx(a.clean, abs=1e-9)
        assert back.solver_iterations <= 60


@pytest.mark.parametrize("seed", range(20))
def test_price_is_strictly_decreasing_and_convex_in_yield(seed):
    rng = random.Random(1000 + seed)
    b, s = random_bond(rng)
    sb = settle(b, s)
    ys = [i / 100 for i in range(-10, 60, 2)]
    ps = [dirty_from_yield(sb, y) for y in ys]
    assert all(p1 > p2 for p1, p2 in zip(ps, ps[1:]))
    second = [p0 - 2 * p1 + p2 for p0, p1, p2 in zip(ps, ps[1:], ps[2:])]
    assert all(d > 0 for d in second)


@pytest.mark.parametrize("seed", range(20))
def test_risk_measures_match_finite_differences(seed):
    rng = random.Random(2000 + seed)
    b, s = random_bond(rng)
    sb = settle(b, s)
    y, h = 0.0613, 1e-5
    a = analytics_at_yield(sb, y)
    up, mid, dn = (dirty_from_yield(sb, y + h), dirty_from_yield(sb, y), dirty_from_yield(sb, y - h))
    assert a.dv01 == pytest.approx((dn - up) / (2 * h) * 1e-4, rel=1e-6)
    assert a.convexity == pytest.approx((up - 2 * mid + dn) / (h * h) / mid, rel=1e-4)
    assert a.macaulay_duration == pytest.approx(a.modified_duration * (1 + y / b.frequency), rel=1e-14)
    assert a.yield_elasticity == pytest.approx(-a.modified_duration * y, rel=1e-14)
    assert 0 < a.macaulay_duration <= sb.t_periods[-1] / b.frequency + 1e-12


def test_accrued_is_zero_on_coupon_date_and_reaches_the_coupon():
    b = Bond(0.0718, D(2023, 7, 24), D(2033, 7, 24), 2, DayCount.THIRTY_360_US)
    assert settle(b, D(2026, 1, 24)).accrued == 0.0
    # One 30/360 day before the coupon: 179/180 of 3.59.
    assert settle(b, D(2026, 1, 23)).accrued == pytest.approx(3.59 * 179 / 180, abs=1e-12)


@pytest.mark.parametrize("dc", ALL_DAY_COUNTS)
def test_dirty_price_rolls_through_a_coupon_date_without_a_jump(dc):
    # At a constant yield, the day-before dirty price is exactly
    # (coupon + day-of dirty price) discounted by the remaining fraction.
    b = Bond(0.065, D(2024, 4, 10), D(2034, 4, 10), 2, dc)
    y = 0.071
    before = settle(b, D(2026, 4, 9))
    after = settle(b, D(2026, 4, 10))
    w = before.t_periods[0]
    coupon = before.amounts[0]
    expected = (coupon + dirty_from_yield(after, y)) * (1 + y / 2) ** -w
    assert dirty_from_yield(before, y) == pytest.approx(expected, rel=1e-13)


def test_ex_coupon_trades_without_the_next_coupon():
    cum = Bond(0.09, D(2024, 5, 1), D(2029, 5, 1), 1, DayCount.ACT_ACT_ICMA)
    ex = Bond(0.09, D(2024, 5, 1), D(2029, 5, 1), 1, DayCount.ACT_ACT_ICMA, ex_coupon_days=15)
    s = D(2026, 4, 20)  # 11 days before the 1 May coupon
    sc, se = settle(cum, s), settle(ex, s)
    assert not sc.ex_coupon and se.ex_coupon
    assert se.accrued == pytest.approx(-9.0 * 11 / 365, abs=1e-12)
    assert len(se.amounts) == len(sc.amounts) - 1
    y = 0.085
    w = sc.t_periods[0]
    # Dirty prices differ by exactly the discounted coupon.
    assert dirty_from_yield(sc, y) - dirty_from_yield(se, y) == pytest.approx(9.0 * (1 + y) ** -w, rel=1e-12)
    # Clean prices differ only by the discounting of that coupon.
    assert clean_from_yield(sc, y) - clean_from_yield(se, y) == pytest.approx(9.0 * ((1 + y) ** -w - 1), rel=1e-9)
    # Outside the window the two bonds are identical.
    assert settle(ex, D(2026, 4, 15)).accrued == settle(cum, D(2026, 4, 15)).accrued


def test_accrual_basis_makes_coupons_follow_period_length():
    b = Bond(0.10, D(2024, 1, 15), D(2026, 1, 15), 2, DayCount.ACT_365F, coupon_basis=CouponBasis.ACCRUAL)
    sb = settle(b, D(2024, 1, 15))
    # 15 Jan -> 15 Jul 2024 is 182 days, 15 Jul 2024 -> 15 Jan 2025 is 184.
    assert sb.amounts[0] == pytest.approx(10 * 182 / 365, rel=1e-15)
    assert sb.amounts[1] == pytest.approx(10 * 184 / 365, rel=1e-15)


# --------------------------------------------------------------------------- edges

def test_one_day_before_maturity():
    b = Bond(0.05, D(2020, 1, 1), D(2027, 1, 1), 2, DayCount.ACT_ACT_ICMA)
    sb = settle(b, D(2026, 12, 31))
    a = analytics_from_clean(sb, 99.99)
    assert math.isfinite(a.yield_) and a.modified_duration < 0.003


def test_hundred_year_monthly_bond():
    b = Bond(0.04, D(2026, 1, 31), D(2126, 1, 31), 12, DayCount.THIRTY_360_US)
    sb = settle(b, D(2026, 3, 3))
    assert len(sb.amounts) == 1199
    a = analytics_from_clean(sb, 87.5)
    assert clean_from_yield(sb, a.yield_) == pytest.approx(87.5, abs=1e-9)


def test_leap_day_maturity_and_issue():
    b = Bond(0.06, D(2024, 2, 29), D(2028, 2, 29), 2, DayCount.ACT_ACT_ISDA)
    sb = settle(b, D(2025, 3, 1))
    assert analytics_from_clean(sb, 101.0).clean == pytest.approx(101.0, abs=1e-9)


def test_negative_yields_are_supported():
    b = Bond(0.001, D(2020, 6, 1), D(2030, 6, 1), 1, DayCount.ACT_ACT_ICMA)
    a = analytics_from_clean(settle(b, D(2026, 6, 1)), 103.0)
    assert a.yield_ < 0


@pytest.mark.parametrize("settlement", [D(2019, 12, 31), D(2030, 6, 1), D(2031, 1, 1)])
def test_settlement_outside_the_bond_life_is_rejected(settlement):
    b = Bond(0.05, D(2020, 6, 1), D(2030, 6, 1), 1)
    with pytest.raises(BondInputError) as err:
        settle(b, settlement)
    assert err.value.field == "settlement_date"


def test_impossible_prices_raise_clear_errors():
    sb = settle(Bond(0.05, D(2020, 6, 1), D(2030, 6, 1), 2), D(2026, 6, 1))
    with pytest.raises(BondInputError):
        yield_from_dirty(sb, 0.0)
    with pytest.raises(BondInputError):
        yield_from_dirty(sb, -5.0)
    with pytest.raises(SolverError, match="below -50%"):
        yield_from_dirty(sb, 10_000.0)
    with pytest.raises(SolverError, match="above 1000%"):
        yield_from_dirty(sb, 1e-9)


def test_yield_at_or_below_minus_frequency_cannot_discount():
    sb = settle(Bond(0.05, D(2020, 6, 1), D(2030, 6, 1), 2), D(2026, 6, 1))
    with pytest.raises(SolverError):
        dirty_from_yield(sb, -2.0)


@pytest.mark.parametrize("kw, field", [
    (dict(coupon_rate=-0.01), "coupon_pct"),
    (dict(frequency=3), "frequency"),
    (dict(maturity_date=D(2020, 6, 1)), "maturity_date"),
    (dict(redemption=0.0), "redemption"),
    (dict(ex_coupon_days=40), "ex_coupon_days"),
])
def test_term_sheet_validation(kw, field):
    base = dict(coupon_rate=0.05, issue_date=D(2020, 6, 1), maturity_date=D(2030, 6, 1))
    base.update(kw)
    with pytest.raises(BondInputError) as err:
        Bond(**base)
    assert err.value.field == field
