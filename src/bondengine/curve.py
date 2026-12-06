"""Market curves: zero curve, par-curve bootstrap, curve pricing and Z-spread.

Curve time is ACT/365F years from the settlement date and zero rates are
continuously compounded. Curve pricing discounts each cash flow to its
*adjusted* payment date, unlike the street yield which uses the unadjusted
coupon dates; the two answer different questions and both are reported.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping, Sequence

from .errors import BondInputError, SolverError
from .pricing import SettledBond

SPREAD_FLOOR = -0.50
SPREAD_CAP = 10.0


class Interpolation(str, Enum):
    LINEAR_ZERO = "linear_zero"  # zero rate linear in time
    LOG_LINEAR_DF = "log_linear_df"  # ln(discount factor) linear in time: flat forwards


@dataclass(frozen=True)
class ZeroCurve:
    times: tuple[float, ...]
    rates: tuple[float, ...]
    interpolation: Interpolation = Interpolation.LINEAR_ZERO

    def __post_init__(self) -> None:
        if len(self.times) == 0 or len(self.times) != len(self.rates):
            raise BondInputError("A curve needs matching tenors and rates.", "curve")
        if any(t <= 0 for t in self.times):
            raise BondInputError("Curve tenors must be positive.", "curve")
        if any(b <= a for a, b in zip(self.times, self.times[1:])):
            raise BondInputError("Curve tenors must be strictly increasing.", "curve")
        if any(not math.isfinite(r) or abs(r) > 1.0 for r in self.rates):
            raise BondInputError("Curve rates must be between -100% and 100%.", "curve")

    def zero_rate(self, t: float) -> float:
        ts, rs = self.times, self.rates
        if t <= ts[0]:
            return rs[0]
        if t >= ts[-1]:
            return rs[-1]
        i = bisect_right(ts, t)
        t0, t1, r0, r1 = ts[i - 1], ts[i], rs[i - 1], rs[i]
        w = (t - t0) / (t1 - t0)
        if self.interpolation is Interpolation.LINEAR_ZERO:
            return r0 + w * (r1 - r0)
        return (r0 * t0 + w * (r1 * t1 - r0 * t0)) / t

    def discount(self, t: float, spread: float = 0.0) -> float:
        return math.exp(-(self.zero_rate(t) + spread) * t)


def bootstrap_par_curve(
    tenors: Sequence[float],
    par_yields: Sequence[float],
    frequency: int = 2,
    interpolation: Interpolation = Interpolation.LINEAR_ZERO,
) -> ZeroCurve:
    """Turn par yields into zero rates.

    Par yields are interpolated linearly onto a regular coupon grid
    (1/f, 2/f, ...), then solved one grid point at a time:
        DF_n = (1 - c/f * sum(DF_1..DF_{n-1})) / (1 + c/f)
    Tenors shorter than one coupon period are treated as zero-coupon points.
    """
    if len(tenors) != len(par_yields) or not tenors:
        raise BondInputError("A par curve needs matching tenors and yields.", "curve")
    if any(b <= a for a, b in zip(tenors, tenors[1:])) or tenors[0] <= 0:
        raise BondInputError("Curve tenors must be positive and strictly increasing.", "curve")

    def par_at(t: float) -> float:
        if t <= tenors[0]:
            return par_yields[0]
        if t >= tenors[-1]:
            return par_yields[-1]
        i = bisect_right(tenors, t)
        w = (t - tenors[i - 1]) / (tenors[i] - tenors[i - 1])
        return par_yields[i - 1] + w * (par_yields[i] - par_yields[i - 1])

    step = 1.0 / frequency
    times: list[float] = []
    rates: list[float] = []
    for t, y in zip(tenors, par_yields):
        if t < step - 1e-12:
            df = (1.0 + y / frequency) ** (-frequency * t)
            times.append(t)
            rates.append(-math.log(df) / t)

    n_max = int(round(tenors[-1] * frequency))
    annuity = 0.0
    for n in range(1, n_max + 1):
        t = n * step
        c = par_at(t) / frequency
        df = (1.0 - c * annuity) / (1.0 + c)
        if df <= 0.0:
            raise BondInputError(
                f"Par curve cannot be bootstrapped beyond {t:g}y (discount factor turns negative).", "curve"
            )
        annuity += df
        times.append(t)
        rates.append(-math.log(df) / t)
    return ZeroCurve(tuple(times), tuple(rates), interpolation)


def curve_from_dict(d: Mapping[str, Any]) -> ZeroCurve:
    try:
        tenors = [float(x) for x in d["tenors"]]
        rates = [float(x) / 100.0 for x in d["rates_pct"]]
    except (KeyError, TypeError, ValueError):
        raise BondInputError("Curve needs numeric 'tenors' (years) and 'rates_pct'.", "curve") from None
    try:
        interp = Interpolation(d.get("interpolation", "linear_zero"))
    except ValueError:
        raise BondInputError("Unknown curve interpolation.", "curve") from None
    kind = d.get("type", "zero")
    if kind == "par":
        return bootstrap_par_curve(tenors, rates, int(d.get("frequency", 2)), interp)
    if kind == "zero":
        return ZeroCurve(tuple(tenors), tuple(rates), interp)
    raise BondInputError("Curve type must be 'zero' or 'par'.", "curve")


# --------------------------------------------------------------------------- pricing

@dataclass(frozen=True)
class CurveAnalytics:
    z_spread: float
    dirty: float
    clean: float
    curve_dirty: float  # price on the curve with zero spread
    spread_duration: float
    spread_dv01: float  # per 100 face, for 1bp of spread


def _flows(sb: SettledBond) -> tuple[tuple[float, ...], tuple[float, ...]]:
    return sb.amounts, tuple(cf.t_years for cf in sb.cashflows)


def _pv(flows, curve: ZeroCurve, z: float) -> tuple[float, float]:
    """Dirty price at spread z and its derivative with respect to z."""
    pv = dpv = 0.0
    for amount, t in zip(*flows):
        v = amount * curve.discount(t, z)
        pv += v
        dpv -= v * t
    return pv, dpv


def dirty_on_curve(sb: SettledBond, curve: ZeroCurve, z: float = 0.0) -> float:
    return _pv(_flows(sb), curve, z)[0]


def z_spread_from_dirty(sb: SettledBond, curve: ZeroCurve, dirty: float) -> float:
    """Solve the constant spread over the zero curve that reprices the bond."""
    if not (dirty > 0.0):
        raise BondInputError("Price must be positive.", "price")
    flows = _flows(sb)
    lo, hi = SPREAD_FLOOR, SPREAD_CAP
    if dirty > _pv(flows, curve, lo)[0] or dirty < _pv(flows, curve, hi)[0]:
        raise SolverError("No Z-spread between -5000bp and +100000bp reprices this bond.")
    z = 0.0
    for _ in range(100):
        pv, dpv = _pv(flows, curve, z)
        diff = pv - dirty
        if abs(diff) <= 1e-12:
            return z
        if diff > 0:
            lo = z
        else:
            hi = z
        nxt = z - diff / dpv if dpv != 0.0 else None
        z = nxt if nxt is not None and lo < nxt < hi else 0.5 * (lo + hi)
        if hi - lo < 1e-15:
            return z
    raise SolverError("Z-spread solver did not converge.")  # pragma: no cover


def analytics_on_curve(sb: SettledBond, curve: ZeroCurve, z: float) -> CurveAnalytics:
    flows = _flows(sb)
    pv, dpv = _pv(flows, curve, z)
    return CurveAnalytics(
        z_spread=z,
        dirty=pv,
        clean=pv - sb.accrued,
        curve_dirty=_pv(flows, curve, 0.0)[0],
        spread_duration=-dpv / pv,
        spread_dv01=-dpv * 1e-4,
    )
