"""Zero curves, par bootstrap and Z-spread."""

import math
from datetime import date

import pytest

from bondengine.curve import (
    Interpolation,
    ZeroCurve,
    analytics_on_curve,
    bootstrap_par_curve,
    curve_from_dict,
    dirty_on_curve,
    z_spread_from_dirty,
)
from bondengine.daycount import DayCount
from bondengine.errors import BondInputError
from bondengine.instrument import Bond
from bondengine.pricing import settle

D = date


def test_linear_zero_interpolation_and_flat_extrapolation():
    c = ZeroCurve((1.0, 3.0), (0.04, 0.06))
    assert c.zero_rate(2.0) == pytest.approx(0.05)
    assert c.zero_rate(0.1) == 0.04
    assert c.zero_rate(50.0) == 0.06


def test_log_linear_discount_factors_give_flat_forwards_between_pillars():
    c = ZeroCurve((1.0, 4.0), (0.03, 0.06), Interpolation.LOG_LINEAR_DF)

    def fwd(a, b):
        return -math.log(c.discount(b) / c.discount(a)) / (b - a)

    assert fwd(1.0, 1.5) == pytest.approx(fwd(3.0, 4.0), rel=1e-12)
    assert c.discount(4.0) == pytest.approx(math.exp(-0.24), rel=1e-15)


def test_zero_coupon_on_a_flat_curve():
    b = Bond(0.0, D(2025, 1, 15), D(2031, 1, 15), 1, DayCount.ACT_365F)
    sb = settle(b, D(2026, 1, 15))  # 15 Jan 2031 is a Wednesday: no adjustment
    t = (D(2031, 1, 15) - D(2026, 1, 15)).days / 365
    assert dirty_on_curve(sb, ZeroCurve((1.0,), (0.065,))) == pytest.approx(100 * math.exp(-0.065 * t), rel=1e-14)


@pytest.mark.parametrize("freq", [1, 2, 4])
def test_bootstrapped_curve_reprices_every_par_bond_to_par(freq):
    tenors = [0.25, 1, 2, 3, 5, 7, 10, 30]
    pars = [0.065, 0.0668, 0.0675, 0.0681, 0.069, 0.0702, 0.0712, 0.0735]
    curve = bootstrap_par_curve(tenors, pars, freq)
    for n in range(1, 30 * freq + 1):
        t = n / freq
        par = _par_at(tenors, pars, t)
        pv = sum(par / freq * curve.discount(i / freq) for i in range(1, n + 1)) + curve.discount(t)
        assert pv == pytest.approx(1.0, abs=1e-12), f"tenor {t}"


def _par_at(tenors, pars, t):
    if t <= tenors[0]:
        return pars[0]
    for (t0, p0), (t1, p1) in zip(zip(tenors, pars), zip(tenors[1:], pars[1:])):
        if t0 <= t <= t1:
            return p0 + (t - t0) / (t1 - t0) * (p1 - p0)
    return pars[-1]


def test_z_spread_round_trip_and_sign():
    curve = curve_from_dict({"type": "zero", "tenors": [0.5, 2, 5, 10], "rates_pct": [6.4, 6.6, 6.9, 7.1]})
    b = Bond(0.0825, D(2023, 9, 1), D(2033, 9, 1), 2, DayCount.ACT_ACT_ICMA)
    sb = settle(b, D(2026, 12, 4))
    for z in (-0.002, 0.0, 0.0125, 0.05):
        dirty = dirty_on_curve(sb, curve, z)
        assert z_spread_from_dirty(sb, curve, dirty) == pytest.approx(z, abs=1e-13)
    cheaper = dirty_on_curve(sb, curve, 0.0) - 2.0
    assert z_spread_from_dirty(sb, curve, cheaper) > 0  # a cheaper bond trades wide of the curve


def test_spread_dv01_matches_bump():
    curve = ZeroCurve((1.0, 10.0), (0.06, 0.07))
    sb = settle(Bond(0.07, D(2024, 3, 1), D(2034, 3, 1), 2), D(2026, 12, 4))
    a = analytics_on_curve(sb, curve, 0.01)
    h = 1e-6
    fd = (dirty_on_curve(sb, curve, 0.01 - h) - dirty_on_curve(sb, curve, 0.01 + h)) / (2 * h) * 1e-4
    assert a.spread_dv01 == pytest.approx(fd, rel=1e-7)


@pytest.mark.parametrize("payload", [
    {"tenors": [1, 1], "rates_pct": [5, 6]},
    {"tenors": [2, 1], "rates_pct": [5, 6]},
    {"tenors": [0, 1], "rates_pct": [5, 6]},
    {"tenors": [1], "rates_pct": [5, 6]},
    {"tenors": [1, 2], "rates_pct": ["x", 6]},
    {"tenors": [1, 2], "rates_pct": [5, 6], "type": "forward"},
])
def test_bad_curves_are_rejected(payload):
    with pytest.raises(BondInputError):
        curve_from_dict(payload)


def test_par_curve_that_cannot_be_bootstrapped():
    with pytest.raises(BondInputError, match="cannot be bootstrapped"):
        # A 120 % two-year par coupon needs a negative discount factor.
        bootstrap_par_curve([1, 2], [0.05, 1.2], 1)
