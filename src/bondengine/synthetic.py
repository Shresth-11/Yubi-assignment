"""Seeded random term sheets for benchmarks, sample data and property tests.

``random.Random(seed)`` makes every generated book reproducible bit for bit.
"""

from __future__ import annotations

import random
from datetime import date, timedelta

from .daycount import DayCount
from .instrument import bond_from_dict
from .pricing import clean_from_yield, settle

DAY_COUNTS = [dc.value for dc in DayCount]
BDCS = ["following", "modified_following", "preceding", "unadjusted"]


def random_row(rng: random.Random, i: int, settlement: date = date(2026, 12, 4)) -> dict:
    frequency = rng.choice([1, 2, 2, 2, 4, 12])
    tenor_years = rng.choice([1, 2, 3, 5, 7, 10, 15, 20, 30, 40])
    zero = rng.random() < 0.08
    issue = settlement - timedelta(days=rng.randint(0, 365 * min(tenor_years, 8)))
    months = tenor_years * 12 + rng.randint(-5, 5)
    y, m = divmod(issue.year * 12 + issue.month - 1 + months, 12)
    maturity = date(y, m + 1, min(issue.day, 28) if rng.random() < 0.7 else _month_end(y, m + 1))
    if maturity <= settlement + timedelta(days=3):
        maturity = settlement + timedelta(days=rng.randint(30, 400))
    coupon = 0.0 if zero else round(rng.uniform(0.5, 12.0), 3)
    by_yield = rng.random() < 0.5
    ytm = round(rng.uniform(-0.5, 14.0), 4)
    row = {
        "id": f"B{i:06d}",
        "coupon_pct": coupon,
        "issue_date": issue.isoformat(),
        "maturity_date": maturity.isoformat(),
        "frequency": frequency,
        "day_count": rng.choice(DAY_COUNTS),
        "business_day_convention": rng.choice(BDCS),
        "coupon_basis": "accrual" if rng.random() < 0.2 else "fixed",
        "ex_coupon_days": rng.choice([0, 0, 0, 7, 15]),
        "redemption": 100,
        "face": rng.choice([100, 1000, 100000, 1000000]),
        "settlement_date": settlement.isoformat(),
        "quote_type": "yield",
        "quote_value": ytm,
    }
    if not by_yield:
        # Quote a realistic price: the clean price at that yield, rounded the
        # way a screen would show it.
        bond = bond_from_dict(row)
        row["quote_type"] = "clean_price"
        row["quote_value"] = round(clean_from_yield(settle(bond, settlement), ytm / 100.0), 4)
    return row


def _month_end(y: int, m: int) -> int:
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return (nxt - timedelta(days=1)).day


def random_rows(n: int, seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    return [random_row(rng, i) for i in range(n)]
