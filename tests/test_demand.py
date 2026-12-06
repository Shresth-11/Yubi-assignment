"""Price elasticity of demand."""

import math
import random

import pytest

from bondengine.demand import fit_demand, t_critical_975
from bondengine.errors import BondInputError


def test_recovers_an_exact_constant_elasticity_curve():
    prices = [96.0, 97.5, 99.0, 100.0, 101.2]
    amounts = [5000 * p ** -3.5 for p in prices]
    fit = fit_demand(prices, amounts)
    assert fit.elasticity == pytest.approx(-3.5, abs=1e-10)
    assert fit.r_squared == pytest.approx(1.0, abs=1e-12)
    assert fit.price_for(fit.quantity_at(98.3)) == pytest.approx(98.3, rel=1e-12)


@pytest.mark.parametrize("seed", range(5))
def test_noisy_data_confidence_interval_covers_the_truth(seed):
    rng = random.Random(seed)
    prices = [rng.uniform(95, 103) for _ in range(60)]
    amounts = [math.exp(math.log(800) - 8.0 * (math.log(p) - math.log(100)) + rng.gauss(0, 0.05)) for p in prices]
    fit = fit_demand(prices, amounts)
    lo, hi = fit.ci95
    assert lo < -8.0 < hi
    assert fit.is_downward_sloping


def test_upward_sloping_data_has_no_clearing_price():
    fit = fit_demand([95, 97, 99], [100, 120, 150])
    assert not fit.is_downward_sloping
    with pytest.raises(BondInputError):
        fit.price_for(130)


@pytest.mark.parametrize("prices, amounts", [
    ([100, 101], [5, 6]),
    ([100, 100, 100], [5, 6, 7]),
    ([100, -1, 102], [5, 6, 7]),
    ([100, 101, 102], [5, 0, 7]),
    ([100, 101, 102], [5, 6]),
])
def test_unusable_observations_are_rejected(prices, amounts):
    with pytest.raises(BondInputError):
        fit_demand(prices, amounts)


def test_t_critical_values():
    assert t_critical_975(1) == 12.706
    assert t_critical_975(30) == 2.042
    assert t_critical_975(60) == pytest.approx(2.000, abs=2e-3)
    assert t_critical_975(10_000) == pytest.approx(1.960, abs=1e-3)
