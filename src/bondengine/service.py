"""Request-level operations shared by the HTTP API and the CLI.

Inputs are plain dicts (parsed JSON or CSV rows); outputs are JSON-ready dicts.
Percent appears only at this boundary: ``coupon_pct``, ``yield_pct``,
``z_spread_bp``. Inside the engine every rate is a decimal.
"""

from __future__ import annotations

import gc
import math
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date
from typing import Any, Iterable, Mapping

import numpy as np

from . import batch
from .curve import ZeroCurve, analytics_on_curve, curve_from_dict, dirty_on_curve, z_spread_from_dirty
from .demand import fit_demand
from .errors import BondInputError, SolverError
from .instrument import Bond, bond_from_dict, parse_date, parse_float, parse_int
from .pricing import (
    SettledBond,
    YieldAnalytics,
    analytics_at_yield,
    analytics_from_clean,
    dirty_from_yield,
    settle,
    yield_from_dirty,
)

QUOTE_TYPES = ("yield", "clean_price", "z_spread")


def settlement_date(bond: Bond, d: Mapping[str, Any]) -> date:
    if d.get("settlement_date"):
        return parse_date(d["settlement_date"], "settlement_date")
    if d.get("trade_date"):
        lag = parse_int(d.get("settlement_days", 1), "settlement_days")
        if not 0 <= lag <= 10:
            raise BondInputError("Settlement lag must be 0 to 10 business days.", "settlement_days")
        trade = parse_date(d["trade_date"], "trade_date")
        return bond.calendar.add_business_days(trade, lag)
    raise BondInputError("Give a settlement date, or a trade date and settlement lag.", "settlement_date")


def _yield_summary(a: YieldAnalytics, sb: SettledBond) -> dict[str, Any]:
    scale = sb.bond.face / 100.0
    return {
        "yield_pct": a.yield_ * 100.0,
        "clean_price": a.clean,
        "dirty_price": a.dirty,
        "accrued": a.accrued,
        "accrued_amount": a.accrued * scale,
        "settlement_amount": a.dirty * scale,
        "macaulay_duration": a.macaulay_duration,
        "modified_duration": a.modified_duration,
        "convexity": a.convexity,
        "dv01": a.dv01,
        "dv01_amount": a.dv01 * scale,
        "yield_elasticity": a.yield_elasticity,
        "solver_iterations": a.solver_iterations,
    }


def _cashflow_table(sb: SettledBond, y: float, curve: ZeroCurve | None, z: float | None) -> list[dict]:
    base = 1.0 + y / sb.frequency
    scale = sb.bond.face / 100.0
    rows = []
    for cf in sb.cashflows:
        df = base ** -cf.t_periods
        row = {
            "accrual_start": cf.accrual_start.isoformat(),
            "accrual_end": cf.accrual_end.isoformat(),
            "payment_date": cf.payment_date.isoformat(),
            "coupon": cf.coupon,
            "principal": cf.principal,
            "amount": cf.amount * scale,
            "t_periods": cf.t_periods,
            "t_years": cf.t_years,
            "discount_factor": df,
            "present_value": cf.amount * df * scale,
        }
        if curve is not None and z is not None:
            row["curve_discount_factor"] = curve.discount(cf.t_years, z)
        rows.append(row)
    return rows


def _price_yield_curve(sb: SettledBond, y: float, span_bp: int = 300, points: int = 61) -> list[list[float]]:
    out = []
    for i in range(points):
        yi = y + (i - (points - 1) / 2) * (2 * span_bp / (points - 1)) * 1e-4
        if 1.0 + yi / sb.frequency <= 0.0:
            continue
        out.append([yi * 100.0, dirty_from_yield(sb, yi) - sb.accrued])
    return out


def price_one(payload: Mapping[str, Any]) -> dict[str, Any]:
    bond = bond_from_dict(payload.get("bond") or {})
    sb = settle(bond, settlement_date(bond, payload))

    quote = payload.get("quote") or {}
    qtype = quote.get("type")
    if qtype not in QUOTE_TYPES:
        raise BondInputError(f"Quote type must be one of {', '.join(QUOTE_TYPES)}.", "quote")
    qvalue = parse_float(quote.get("value"), "quote")

    curve = curve_from_dict(payload["curve"]) if payload.get("curve") else None
    if qtype == "z_spread" and curve is None:
        raise BondInputError("Pricing from a Z-spread needs a curve.", "curve")

    if qtype == "yield":
        a = analytics_at_yield(sb, qvalue / 100.0)
    elif qtype == "clean_price":
        a = analytics_from_clean(sb, qvalue)
    else:
        dirty = dirty_on_curve(sb, curve, qvalue / 1e4)
        y, iters = yield_from_dirty(sb, dirty)
        a = analytics_at_yield(sb, y, iters)

    result: dict[str, Any] = {
        "settlement_date": sb.settlement.isoformat(),
        "ex_coupon": sb.ex_coupon,
        "current_period": {
            "start": sb.current.start.isoformat(),
            "end": sb.current.end.isoformat(),
            "regular": sb.current.is_regular,
        },
        "face": bond.face,
        **_yield_summary(a, sb),
    }

    z = None
    if curve is not None:
        z = qvalue / 1e4 if qtype == "z_spread" else z_spread_from_dirty(sb, curve, a.dirty)
        c = analytics_on_curve(sb, curve, z)
        result["curve"] = {
            "z_spread_bp": c.z_spread * 1e4,
            "curve_clean_price": c.curve_dirty - sb.accrued,
            "spread_duration": c.spread_duration,
            "spread_dv01": c.spread_dv01,
            "zero_curve": [[t, r * 100.0] for t, r in zip(curve.times, curve.rates)],
        }

    result["cashflows"] = _cashflow_table(sb, a.yield_, curve, z)
    result["price_yield_curve"] = _price_yield_curve(sb, a.yield_)
    return result


# --------------------------------------------------------------------------- batch

BATCH_FIELDS = (
    "id", "settlement_date", "status", "yield_pct", "clean_price", "dirty_price", "accrued",
    "macaulay_duration", "modified_duration", "convexity", "dv01", "message",
)


@contextmanager
def _gc_paused():
    """Compiling a book allocates millions of small acyclic objects (dates,
    tuples). CPython's cycle collector rescans them over and over while they
    are being created; pausing it during compile cuts cold-start time by more
    than half at 100k bonds (see bench). Reference counting still frees
    everything, and nothing created here forms a cycle."""
    was_enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was_enabled:
            gc.enable()


def price_rows(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Price many CSV/JSON rows. A bad row becomes an error row; it never
    stops the rest of the book."""
    with _gc_paused():
        parsed, results = _compile_rows(rows)
    if parsed:
        _reprice(parsed, results)
    return results


def _compile_rows(rows: Iterable[Mapping[str, Any]]):
    parsed: list[tuple[int, SettledBond, float, float]] = []
    results: list[dict[str, Any]] = []
    for i, row in enumerate(rows):
        res: dict[str, Any] = {"id": row.get("id", str(i + 1)), "status": "ok", "message": ""}
        results.append(res)
        try:
            bond = bond_from_dict(row)
            sb = settle(bond, settlement_date(bond, row))
            res["settlement_date"] = sb.settlement.isoformat()
            qtype = (row.get("quote_type") or "").strip().lower()
            qval = parse_float(row.get("quote_value"), "quote_value")
            if qtype == "yield":
                parsed.append((i, sb, qval / 100.0, math.nan))
            elif qtype == "clean_price":
                parsed.append((i, sb, math.nan, qval))
            else:
                raise BondInputError("quote_type must be 'yield' or 'clean_price'.", "quote_type")
        except (BondInputError, SolverError) as exc:
            res["status"] = "error"
            res["message"] = str(exc)
    return parsed, results


def _reprice(parsed, results) -> None:
    idx = [p[0] for p in parsed]
    out = batch.price_book(
        [p[1] for p in parsed],
        yields=np.array([p[2] for p in parsed]),
        cleans=np.array([p[3] for p in parsed]),
    )
    for k, i in enumerate(idx):
        res = results[i]
        status = int(out["status"][k])
        if status != batch.STATUS_OK:
            res["status"] = "error"
            res["message"] = batch.STATUS_MESSAGES[status]
            continue
        res.update(
            yield_pct=float(out["yield"][k]) * 100.0,
            clean_price=float(out["clean"][k]),
            dirty_price=float(out["dirty"][k]),
            accrued=float(out["accrued"][k]),
            macaulay_duration=float(out["macaulay_duration"][k]),
            modified_duration=float(out["modified_duration"][k]),
            convexity=float(out["convexity"][k]),
            dv01=float(out["dv01"][k]),
        )


# --------------------------------------------------------------------------- demand

def demand_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    obs = payload.get("observations") or []
    try:
        prices = [float(o["price"]) for o in obs]
        amounts = [float(o["amount"]) for o in obs]
    except (KeyError, TypeError, ValueError):
        raise BondInputError("Each observation needs a numeric price and amount.", "observations") from None
    fit = fit_demand(prices, amounts)
    out: dict[str, Any] = asdict(fit)
    out["downward_sloping"] = fit.is_downward_sloping
    lo, hi = min(prices), max(prices)
    pad = (hi - lo) * 0.15 or 1.0
    grid = [lo - pad + (hi - lo + 2 * pad) * i / 40 for i in range(41)]
    out["fitted_curve"] = [[p, fit.quantity_at(p)] for p in grid if p > 0]

    target = payload.get("target_amount")
    if target not in (None, "") and fit.is_downward_sloping:
        price = fit.price_for(parse_float(target, "target_amount"))
        out["clearing_price"] = price
        if payload.get("bond"):
            bond = bond_from_dict(payload["bond"])
            sb = settle(bond, settlement_date(bond, payload))
            y, _ = yield_from_dirty(sb, price + sb.accrued)
            out["clearing_yield_pct"] = y * 100.0
    return out
