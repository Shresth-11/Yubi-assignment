"""Price elasticity of demand for a bond offering.

Given past offers (price offered, amount the market took), fit a
constant-elasticity demand curve

    ln Q = a + e * ln P

by ordinary least squares. ``e`` is the price elasticity of demand: a 1 %
higher price changes demand by e %. Inverting the curve gives the price at
which a target amount clears, and the pricing engine turns that price into the
yield an issuer would have to offer.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from .errors import BondInputError

# Two-sided 95 % Student-t critical values for 1..30 degrees of freedom.
_T975 = (
    12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
    2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
    2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042,
)


def t_critical_975(df: int) -> float:
    if df <= 0:
        raise ValueError("degrees of freedom must be positive")
    if df <= 30:
        return _T975[df - 1]
    z = 1.959963984540054  # Cornish-Fisher expansion around the normal quantile
    return z + (z**3 + z) / (4 * df) + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * df * df)


@dataclass(frozen=True)
class DemandFit:
    elasticity: float
    intercept: float
    std_error: float
    ci95: tuple[float, float]
    r_squared: float
    n: int

    @property
    def is_downward_sloping(self) -> bool:
        return self.elasticity < 0.0

    def quantity_at(self, price: float) -> float:
        return math.exp(self.intercept + self.elasticity * math.log(price))

    def price_for(self, quantity: float) -> float:
        if quantity <= 0:
            raise BondInputError("Target amount must be positive.", "target_amount")
        if not self.is_downward_sloping:
            raise BondInputError(
                "Demand in this data does not fall as price rises, so no clearing price exists.",
                "observations",
            )
        return math.exp((math.log(quantity) - self.intercept) / self.elasticity)


def fit_demand(prices: Sequence[float], quantities: Sequence[float]) -> DemandFit:
    if len(prices) != len(quantities):
        raise BondInputError("Each observation needs a price and an amount.", "observations")
    n = len(prices)
    if n < 3:
        raise BondInputError("At least three observations are needed to fit demand.", "observations")
    if any(not (p > 0) for p in prices) or any(not (q > 0) for q in quantities):
        raise BondInputError("Prices and amounts must be positive.", "observations")

    x = [math.log(p) for p in prices]
    y = [math.log(q) for q in quantities]
    mx = math.fsum(x) / n
    my = math.fsum(y) / n
    sxx = math.fsum((xi - mx) ** 2 for xi in x)
    if sxx <= 1e-18:
        raise BondInputError("All observations share one price; elasticity cannot be measured.", "observations")
    sxy = math.fsum((xi - mx) * (yi - my) for xi, yi in zip(x, y))
    slope = sxy / sxx
    intercept = my - slope * mx

    residuals = [yi - (intercept + slope * xi) for xi, yi in zip(x, y)]
    sse = math.fsum(r * r for r in residuals)
    sst = math.fsum((yi - my) ** 2 for yi in y)
    r2 = 1.0 - sse / sst if sst > 0 else 1.0
    dof = n - 2
    se = math.sqrt(sse / dof / sxx) if dof > 0 else float("inf")
    half = t_critical_975(dof) * se
    return DemandFit(slope, intercept, se, (slope - half, slope + half), r2, n)
