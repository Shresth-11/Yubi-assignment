"""Post-run invariant checks.

Every row the vectorised batch path priced is re-derived independently with
the scalar engine, and the properties that must hold for any fixed-coupon bond
are asserted. ``make run`` exits non-zero if a single row fails.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

from .instrument import bond_from_dict
from .pricing import analytics_at_yield, clean_from_yield, settle, yield_from_dirty
from .service import settlement_date

TOL_PRICE = 1e-9  # per 100 face
TOL_YIELD = 1e-10  # decimal


def check_results(rows: Sequence[Mapping[str, Any]], results: Sequence[Mapping[str, Any]]) -> list[str]:
    failures: list[str] = []
    for row, res in zip(rows, results):
        if res["status"] != "ok":
            continue
        rid = res["id"]

        def fail(msg: str) -> None:
            failures.append(f"row {rid}: {msg}")

        values = [res[k] for k in ("yield_pct", "clean_price", "dirty_price", "accrued",
                                   "modified_duration", "convexity", "dv01")]
        if not all(math.isfinite(v) for v in values):
            fail("non-finite output")
            continue

        bond = bond_from_dict(row)
        sb = settle(bond, settlement_date(bond, row))
        y = res["yield_pct"] / 100.0

        # 1. Scalar engine agrees with the vectorised batch path.
        scalar = analytics_at_yield(sb, y)
        if abs(scalar.clean - res["clean_price"]) > TOL_PRICE:
            fail(f"batch/scalar price mismatch {scalar.clean} vs {res['clean_price']}")

        # 2. Price -> yield -> price round trip.
        y_back, _ = yield_from_dirty(sb, res["dirty_price"])
        if abs(y_back - y) > TOL_YIELD:
            fail(f"yield round trip drifted by {y_back - y:.3e}")
        if abs(clean_from_yield(sb, y_back) - res["clean_price"]) > TOL_PRICE:
            fail("price round trip drifted")

        # 3. Accounting identity.
        if abs(res["dirty_price"] - res["clean_price"] - res["accrued"]) > 1e-12 * max(1.0, res["dirty_price"]):
            fail("dirty != clean + accrued")

        # 4. Risk signs and bounds for positive cash flows.
        if not (res["dv01"] > 0 and res["modified_duration"] > 0 and res["convexity"] > 0):
            fail("risk measures must be positive")
        years_left = sb.t_periods[-1] / sb.frequency
        if res["macaulay_duration"] > years_left + 1e-9:
            fail("Macaulay duration exceeds time to maturity")
    return failures
