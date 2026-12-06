"""Regenerate data/sample_bonds.csv and data/adversarial_rows.csv.

    python tools/make_sample_data.py

The first rows are hand-written term sheets in common Indian and global
conventions; the rest come from the seeded generator, so the file is
reproducible byte for byte.
"""

import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bondengine.synthetic import random_rows  # noqa: E402

FIELDS = [
    "id", "coupon_pct", "issue_date", "maturity_date", "frequency", "day_count",
    "business_day_convention", "coupon_basis", "ex_coupon_days", "redemption", "face",
    "first_coupon_date", "settlement_date", "quote_type", "quote_value",
]

HAND = [
    # 10y G-Sec style: semi-annual, 30/360
    dict(id="GSEC-2033", coupon_pct=7.18, issue_date="2023-07-24", maturity_date="2033-07-24", frequency=2,
         day_count="30_360_bond_basis", quote_type="yield", quote_value=6.58, face=10000000),
    # Corporate NCD: annual ACT/ACT, record date 15 days before coupon, settling inside it
    dict(id="NCD-2030-EX", coupon_pct=8.75, issue_date="2025-03-28", maturity_date="2030-03-28", frequency=1,
         day_count="act_act_icma", ex_coupon_days=15, settlement_date="2027-03-20",
         quote_type="clean_price", quote_value=101.15, face=1000000),
    # Zero coupon, annual compounding
    dict(id="ZCB-2029", coupon_pct=0, issue_date="2024-11-15", maturity_date="2029-11-15", frequency=1,
         day_count="act_365f", quote_type="yield", quote_value=7.4, face=500000),
    # Long first coupon
    dict(id="LONG-FIRST", coupon_pct=6.9, issue_date="2026-01-10", first_coupon_date="2026-09-15",
         maturity_date="2031-03-15", frequency=2, day_count="act_act_icma", quote_type="clean_price",
         quote_value=99.4, face=100),
    # Month-end maturity, EOM rule, quarterly
    dict(id="EOM-QTR", coupon_pct=7.9, issue_date="2025-04-30", maturity_date="2028-04-30", frequency=4,
         day_count="30e_360", quote_type="yield", quote_value=7.65, face=100),
    # Monthly-pay, by-days coupons
    dict(id="MONTHLY-ACT365", coupon_pct=9.5, issue_date="2025-06-05", maturity_date="2028-06-05", frequency=12,
         day_count="act_365f", coupon_basis="accrual", quote_type="clean_price", quote_value=100.6, face=100000),
    # Negative-yield style quote
    dict(id="NEG-YIELD", coupon_pct=0.1, issue_date="2020-06-01", maturity_date="2030-06-01", frequency=1,
         day_count="act_act_icma", quote_type="clean_price", quote_value=103.0, face=100),
    # Leap-day maturity, ISDA
    dict(id="LEAP-ISDA", coupon_pct=6.0, issue_date="2024-02-29", maturity_date="2028-02-29", frequency=2,
         day_count="act_act_isda", quote_type="yield", quote_value=6.2, face=100),
]

ADVERSARIAL = [
    dict(id="BAD-DATE", coupon_pct=7, issue_date="2025-01-01", maturity_date="2031-02-30", quote_type="yield", quote_value=7),
    dict(id="NEG-PRICE", coupon_pct=7, issue_date="2025-01-01", maturity_date="2031-01-01", quote_type="clean_price", quote_value=-4),
    dict(id="MATURED", coupon_pct=7, issue_date="2015-01-01", maturity_date="2020-01-01", quote_type="yield", quote_value=7),
    dict(id="UNKNOWN-DC", coupon_pct=7, issue_date="2025-01-01", maturity_date="2031-01-01", day_count="ACT/366", quote_type="yield", quote_value=7),
    dict(id="ABSURD-PRICE", coupon_pct=7, issue_date="2025-01-01", maturity_date="2031-01-01", quote_type="clean_price", quote_value=1e9),
    dict(id="NO-QUOTE-TYPE", coupon_pct=7, issue_date="2025-01-01", maturity_date="2031-01-01", quote_type="", quote_value=7),
    dict(id="YIELD-MINUS-250", coupon_pct=7, issue_date="2025-01-01", maturity_date="2031-01-01", quote_type="yield", quote_value=-250),
    dict(id="FREQ-3", coupon_pct=7, issue_date="2025-01-01", maturity_date="2031-01-01", frequency=3, quote_type="yield", quote_value=7),
    dict(id="OFF-CYCLE-FIRST", coupon_pct=7, issue_date="2025-01-01", first_coupon_date="2025-05-03", maturity_date="2031-01-01", quote_type="yield", quote_value=7),
    dict(id="OK-CONTROL", coupon_pct=7, issue_date="2025-01-01", maturity_date="2031-01-01", quote_type="yield", quote_value=7),
]

DEFAULTS = dict(frequency=2, day_count="30_360_us", business_day_convention="following", coupon_basis="fixed",
                ex_coupon_days=0, redemption=100, face=100, first_coupon_date="", settlement_date="2026-12-04")


def write(path: Path, rows: list[dict]) -> None:
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({**DEFAULTS, **{k: v for k, v in r.items() if k in FIELDS}})


if __name__ == "__main__":
    write(ROOT / "data" / "sample_bonds.csv", HAND + random_rows(5000 - len(HAND), seed=2026))
    write(ROOT / "data" / "adversarial_rows.csv", ADVERSARIAL)
    print("wrote data/sample_bonds.csv and data/adversarial_rows.csv")
