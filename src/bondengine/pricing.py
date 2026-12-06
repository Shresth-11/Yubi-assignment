"""Yield-based pricing: settlement, accrued interest, price <-> yield, risk.

All prices are per 100 of face. ``Bond.face`` only scales cash amounts at the
edge (API/CSV), which keeps the hot loops free of notional bookkeeping.

Yield convention (ICMA / "street"): cash flow k is discounted by
(1 + y/f) ** -t_k, where t_k counts regular coupon periods from settlement,
measured on *unadjusted* coupon dates with the bond's own day count. The first
t is the fraction of the current period still to run; each later period adds
its length in periods (1.0 when regular).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from typing import NamedTuple

from .daycount import DayCount, year_fraction
from .errors import BondInputError, SolverError
from .instrument import Bond, CouponBasis
from .schedule import Period, build_schedule, period_units

YIELD_FLOOR = -0.50  # -50 %: below this a quote is almost certainly a typo
YIELD_CAP = 10.0  # 1000 %
PRICE_RTOL = 1e-12  # converged when |price error| <= 1e-12 x target price
YIELD_STEP_TOL = 1e-15  # ... or when the next step moves the yield by less than this
MAX_ITER = 100


class Cashflow(NamedTuple):
    accrual_start: date
    accrual_end: date
    payment_date: date
    coupon: float  # per 100 face
    principal: float  # per 100 face
    t_periods: float  # discount exponent under the yield convention
    t_years: float  # ACT/365F settlement -> payment date, for curve discounting

    @property
    def amount(self) -> float:
        return self.coupon + self.principal


@dataclass(frozen=True)
class SettledBond:
    """A bond frozen at one settlement date: everything that does not depend
    on the market level is computed once here and reused by every quote.

    Only the two arrays the solvers need are built eagerly; the descriptive
    cash-flow rows are assembled on demand for the detailed single-bond view.
    """

    bond: Bond
    settlement: date
    accrued: float  # per 100; negative when trading ex-coupon
    ex_coupon: bool
    current: Period
    amounts: tuple[float, ...]
    t_periods: tuple[float, ...]
    _periods: tuple[Period, ...]  # periods that pay something, aligned with amounts

    @property
    def frequency(self) -> int:
        return self.bond.frequency

    @property
    def cashflows(self) -> tuple[Cashflow, ...]:
        out = []
        last_end = self.bond.maturity_date
        for p, amount, t in zip(self._periods, self.amounts, self.t_periods):
            principal = self.bond.redemption if p.end == last_end else 0.0
            out.append(Cashflow(
                p.start, p.end, p.payment_date, amount - principal, principal, t,
                max(0.0, (p.payment_date - self.settlement).days / 365.0),
            ))
        return tuple(out)


# --------------------------------------------------------------------------- coupons

def _fraction(bond: Bond, period: Period, a: date, b: date) -> float:
    """Day-count year fraction for [a, b] inside ``period``."""
    if bond.day_count is DayCount.ACT_ACT_ICMA:
        return period_units(bond.day_count, period.bounds, a, b) / bond.frequency
    return year_fraction(bond.day_count, a, b)


def interest_between(bond: Bond, period: Period, a: date, b: date) -> float:
    """Interest (per 100) earned over [a, b] inside one period."""
    if bond.coupon_rate == 0.0 or b <= a:
        return 0.0
    if bond.coupon_basis is CouponBasis.FIXED:
        return 100.0 * bond.coupon_rate / bond.frequency * period_units(bond.day_count, period.bounds, a, b)
    return 100.0 * bond.coupon_rate * _fraction(bond, period, a, b)


def coupon_amount(bond: Bond, period: Period) -> float:
    if bond.coupon_basis is CouponBasis.FIXED:
        return 100.0 * bond.coupon_rate / bond.frequency * period.units
    return interest_between(bond, period, period.start, period.end)


# --------------------------------------------------------------------------- settlement

@lru_cache(maxsize=131_072)
def settle(bond: Bond, settlement: date) -> SettledBond:
    if settlement < bond.issue_date:
        raise BondInputError("Settlement is before the issue date.", "settlement_date")
    if settlement >= bond.maturity_date:
        raise BondInputError("Settlement is on or after maturity; nothing is left to price.", "settlement_date")

    periods = build_schedule(bond)
    idx = next(i for i, p in enumerate(periods) if p.end > settlement)
    current = periods[idx]
    conv = bond.day_count

    ex = bond.ex_coupon_days > 0 and (current.end - settlement).days <= bond.ex_coupon_days
    if ex:
        # The seller keeps the coupon; the buyer is compensated for the days
        # from settlement to the coupon date with negative accrued.
        accrued = -interest_between(bond, current, settlement, current.end)
    else:
        accrued = interest_between(bond, current, current.start, settlement)

    amounts: list[float] = []
    times: list[float] = []
    paying: list[Period] = []
    t = period_units(conv, current.bounds, settlement, current.end)
    last = len(periods) - 1
    for i in range(idx, len(periods)):
        p = periods[i]
        if i > idx:
            t += p.units
        coupon = 0.0 if (i == idx and ex) else coupon_amount(bond, p)
        amount = coupon + bond.redemption if i == last else coupon
        if amount == 0.0:
            continue
        amounts.append(amount)
        times.append(t)
        paying.append(p)

    return SettledBond(
        bond=bond,
        settlement=settlement,
        accrued=accrued,
        ex_coupon=ex,
        current=current,
        amounts=tuple(amounts),
        t_periods=tuple(times),
        _periods=tuple(paying),
    )


# --------------------------------------------------------------------------- price / yield

def _pv_and_derivatives(amounts, times, f: int, y: float) -> tuple[float, float, float]:
    """Dirty price and its first two derivatives with respect to yield."""
    base = 1.0 + y / f
    if base <= 0.0:
        raise SolverError(f"Yield {y:.4%} is at or below -{f * 100}% and cannot discount.")
    pv = d1 = d2 = 0.0
    for a, t in zip(amounts, times):
        v = a * base ** -t
        pv += v
        d1 -= v * t
        d2 += v * t * (t + 1.0)
    return pv, d1 / (f * base), d2 / (f * f * base * base)


def dirty_from_yield(sb: SettledBond, y: float) -> float:
    base = 1.0 + y / sb.frequency
    if base <= 0.0:
        raise SolverError(f"Yield {y:.4%} cannot discount at this frequency.")
    return sum(a * base ** -t for a, t in zip(sb.amounts, sb.t_periods))


def clean_from_yield(sb: SettledBond, y: float) -> float:
    return dirty_from_yield(sb, y) - sb.accrued


def yield_from_dirty(sb: SettledBond, dirty: float) -> tuple[float, int]:
    """Solve dirty(y) = target. Returns (yield, iterations).

    Dirty price is strictly decreasing and convex in yield for positive cash
    flows, so the root is unique. Newton runs inside a bracket that shrinks
    every step; any Newton step leaving the bracket is replaced by bisection,
    which makes convergence guaranteed rather than likely.
    """
    if not (dirty > 0.0):
        raise BondInputError("Price must be positive.", "price")
    amounts, times, f = sb.amounts, sb.t_periods, sb.frequency

    lo, hi = YIELD_FLOOR, YIELD_CAP
    if dirty > dirty_from_yield(sb, lo):
        raise SolverError("This price implies a yield below -50%. Check the quote.")
    if dirty < dirty_from_yield(sb, hi):
        raise SolverError("This price implies a yield above 1000%. Check the quote.")

    tol = PRICE_RTOL * dirty  # relative: a deep-discount zero at 1e-10 still solves exactly
    y = _initial_guess(sb, dirty)
    for it in range(1, MAX_ITER + 1):
        pv, d1, _ = _pv_and_derivatives(amounts, times, f, y)
        diff = pv - dirty
        if abs(diff) <= tol:
            return y, it
        if diff > 0.0:
            lo = y  # price too high -> yield must rise
        else:
            hi = y
        newton = y - diff / d1 if d1 != 0.0 else None
        nxt = newton if newton is not None and lo < newton < hi else 0.5 * (lo + hi)
        if abs(nxt - y) <= YIELD_STEP_TOL:
            return nxt, it
        y = nxt
    raise SolverError("Yield solver did not converge.")  # pragma: no cover


def _initial_guess(sb: SettledBond, dirty: float) -> float:
    """Textbook approximation: (coupon + pull-to-par per year) / average price."""
    b = sb.bond
    years = max(sb.t_periods[-1] / b.frequency, 1e-6)
    clean = dirty - sb.accrued
    guess = (100.0 * b.coupon_rate + (b.redemption - clean) / years) / ((b.redemption + clean) / 2.0)
    return min(max(guess, YIELD_FLOOR + 1e-6), YIELD_CAP - 1e-6)


# --------------------------------------------------------------------------- analytics

@dataclass(frozen=True)
class YieldAnalytics:
    yield_: float
    clean: float
    dirty: float
    accrued: float
    macaulay_duration: float  # years
    modified_duration: float
    convexity: float
    dv01: float  # price change per 100 face for 1bp, positive number
    yield_elasticity: float  # % price change per 1 % relative change in yield
    solver_iterations: int = 0


def analytics_at_yield(sb: SettledBond, y: float, iterations: int = 0) -> YieldAnalytics:
    f = sb.frequency
    pv, d1, d2 = _pv_and_derivatives(sb.amounts, sb.t_periods, f, y)
    mod = -d1 / pv
    return YieldAnalytics(
        yield_=y,
        clean=pv - sb.accrued,
        dirty=pv,
        accrued=sb.accrued,
        macaulay_duration=mod * (1.0 + y / f),
        modified_duration=mod,
        convexity=d2 / pv,
        dv01=-d1 * 1e-4,
        yield_elasticity=-mod * y,
        solver_iterations=iterations,
    )


def analytics_from_clean(sb: SettledBond, clean: float) -> YieldAnalytics:
    y, iterations = yield_from_dirty(sb, clean + sb.accrued)
    return analytics_at_yield(sb, y, iterations)
