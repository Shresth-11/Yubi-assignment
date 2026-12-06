"""Vectorised pricing for a book of bonds.

The work is split in two:

compile   per bond, in Python: schedule, accrued, cash flows and discount
          exponents (``pricing.settle``). Depends only on the term sheet and
          settlement date, so it is cached and done once per book.
reprice   for the whole book at once, in NumPy: price <-> yield and risk.
          This is what runs again every time market levels move.

Bonds are sorted by number of remaining cash flows and processed in chunks,
each padded only to its own longest bond, so one 100-year monthly bond does
not inflate the memory of a chunk of 2-year notes.

The vectorised solver mirrors ``pricing.yield_from_dirty`` step for step
(same bracket, guess and tolerances); tests/test_batch.py holds the two to
1e-10 of each other.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np

from .pricing import MAX_ITER, PRICE_RTOL, YIELD_CAP, YIELD_FLOOR, YIELD_STEP_TOL, SettledBond

CHUNK = 8192

STATUS_OK = 0
STATUS_BAD_PRICE = 1
STATUS_BELOW_FLOOR = 2
STATUS_ABOVE_CAP = 3
STATUS_BAD_YIELD = 4
STATUS_MESSAGES = {
    STATUS_BAD_PRICE: "Price must be positive.",
    STATUS_BELOW_FLOOR: "This price implies a yield below -50%. Check the quote.",
    STATUS_ABOVE_CAP: "This price implies a yield above 1000%. Check the quote.",
    STATUS_BAD_YIELD: "Yield is missing or too negative to discount.",
}


@dataclass
class _Chunk:
    amounts: np.ndarray  # (n, m), zero padded
    times: np.ndarray  # (n, m)
    freq: np.ndarray  # (n,)
    accrued: np.ndarray
    coupon_pct: np.ndarray
    redemption: np.ndarray
    years: np.ndarray  # time to last cash flow, years

    def take(self, idx: np.ndarray) -> "_Chunk":
        return _Chunk(*(getattr(self, f)[idx] for f in self.__dataclass_fields__))


def _compile(settled: Sequence[SettledBond]) -> _Chunk:
    n = len(settled)
    m = max(len(sb.amounts) for sb in settled)
    amounts = np.zeros((n, m))
    times = np.zeros((n, m))
    for i, sb in enumerate(settled):
        k = len(sb.amounts)
        amounts[i, :k] = sb.amounts
        times[i, :k] = sb.t_periods
    freq = np.array([sb.frequency for sb in settled], dtype=float)
    return _Chunk(
        amounts=amounts,
        times=times,
        freq=freq,
        accrued=np.array([sb.accrued for sb in settled]),
        coupon_pct=np.array([100.0 * sb.bond.coupon_rate for sb in settled]),
        redemption=np.array([sb.bond.redemption for sb in settled]),
        years=np.array([max(sb.t_periods[-1], 0.0) for sb in settled]) / freq,
    )


def _pv(amounts, times, freq, y, order: int = 0):
    base = 1.0 + y / freq
    v = amounts * np.exp(-times * np.log(base)[:, None])
    pv = v.sum(axis=1)
    if order == 0:
        return pv
    vt = v * times
    d1 = -vt.sum(axis=1) / (freq * base)
    if order == 1:
        return pv, d1
    d2 = (vt * (times + 1.0)).sum(axis=1) / (freq * freq * base * base)
    return pv, d1, d2


def _solve(c: _Chunk, dirty: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = len(dirty)
    y = np.full(n, np.nan)
    iters = np.zeros(n, dtype=np.int64)
    status = np.zeros(n, dtype=np.int8)

    lo = np.full(n, YIELD_FLOOR)
    hi = np.full(n, YIELD_CAP)
    status[~(dirty > 0)] = STATUS_BAD_PRICE
    status[(status == 0) & (dirty > _pv(c.amounts, c.times, c.freq, lo))] = STATUS_BELOW_FLOOR
    status[(status == 0) & (dirty < _pv(c.amounts, c.times, c.freq, hi))] = STATUS_ABOVE_CAP

    idx = np.flatnonzero(status == 0)
    clean = dirty[idx] - c.accrued[idx]
    guess = (c.coupon_pct[idx] + (c.redemption[idx] - clean) / np.maximum(c.years[idx], 1e-6)) / (
        (c.redemption[idx] + clean) / 2.0
    )
    cur = np.clip(guess, YIELD_FLOOR + 1e-6, YIELD_CAP - 1e-6)
    lo_a, hi_a, tgt = lo[idx], hi[idx], dirty[idx]

    for it in range(1, MAX_ITER + 1):
        if idx.size == 0:
            break
        pv, d1 = _pv(c.amounts[idx], c.times[idx], c.freq[idx], cur, order=1)
        diff = pv - tgt
        done = np.abs(diff) <= PRICE_RTOL * tgt
        lo_a = np.where(diff > 0, cur, lo_a)
        hi_a = np.where(diff > 0, hi_a, cur)
        with np.errstate(divide="ignore", invalid="ignore"):
            newton = cur - diff / d1
        inside = (newton > lo_a) & (newton < hi_a) & np.isfinite(newton)
        nxt = np.where(inside, newton, 0.5 * (lo_a + hi_a))
        tiny_step = ~done & (np.abs(nxt - cur) <= YIELD_STEP_TOL)
        finished = done | tiny_step
        y[idx[done]] = cur[done]
        y[idx[tiny_step]] = nxt[tiny_step]
        iters[idx[finished]] = it
        keep = ~finished
        idx, cur, lo_a, hi_a, tgt = idx[keep], nxt[keep], lo_a[keep], hi_a[keep], tgt[keep]
    return y, iters, status


def price_book(
    settled: Sequence[SettledBond],
    *,
    yields: np.ndarray | None = None,
    cleans: np.ndarray | None = None,
    chunk: int = CHUNK,
) -> dict[str, np.ndarray]:
    """Price every bond from a yield, or solve its yield from a clean price.

    Rows with a finite yield are priced from it; the rest are solved from
    their clean price. Returns per-row arrays in input order, with
    ``status`` set to one of the STATUS_* codes.
    """
    n = len(settled)
    yields = np.full(n, np.nan) if yields is None else np.asarray(yields, dtype=float)
    cleans = np.full(n, np.nan) if cleans is None else np.asarray(cleans, dtype=float)
    out = {k: np.full(n, np.nan) for k in (
        "yield", "clean", "dirty", "accrued", "macaulay_duration",
        "modified_duration", "convexity", "dv01",
    )}
    out["iterations"] = np.zeros(n, dtype=np.int64)
    out["status"] = np.zeros(n, dtype=np.int8)

    order = sorted(range(n), key=lambda i: len(settled[i].amounts))
    for s in range(0, n, chunk):
        rows = np.array(order[s : s + chunk])
        c = _compile([settled[i] for i in rows])
        y = yields[rows].copy()
        by_price = np.isnan(y)
        if by_price.any():
            sub = np.flatnonzero(by_price)
            dirty_target = cleans[rows[sub]] + c.accrued[sub]
            ys, it, st = _solve(c.take(sub), dirty_target)
            y[sub] = ys
            out["iterations"][rows[sub]] = it
            out["status"][rows[sub]] = st

        good = np.isfinite(y) & (y / c.freq > -1.0)
        out["status"][rows[~by_price & ~good]] = STATUS_BAD_YIELD
        g = np.flatnonzero(good)
        if g.size:
            pv, d1, d2 = _pv(c.amounts[g], c.times[g], c.freq[g], y[g], order=2)
            mod = -d1 / pv
            r = rows[g]
            out["yield"][r] = y[g]
            out["dirty"][r] = pv
            out["accrued"][r] = c.accrued[g]
            out["clean"][r] = pv - c.accrued[g]
            out["modified_duration"][r] = mod
            out["macaulay_duration"][r] = mod * (1.0 + y[g] / c.freq[g])
            out["convexity"][r] = d2 / pv
            out["dv01"][r] = -d1 * 1e-4
    return out
