"""Benchmarks. ``python -m bondengine bench --bonds 100000``

Everything is seeded, so two runs on the same machine price identical books.
Timings use time.perf_counter; each throughput figure is the median of
several runs after a warm-up.
"""

from __future__ import annotations

import gc
import json
import os
import platform
import statistics
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import numpy as np

from . import pricing, schedule
from .batch import price_book
from .instrument import bond_from_dict
from .pricing import analytics_at_yield, analytics_from_clean, settle
from .service import price_rows, settlement_date
from .synthetic import random_rows


def _median_time(fn, repeat: int = 5) -> float:
    fn()
    times = []
    for _ in range(repeat):
        t = time.perf_counter()
        fn()
        times.append(time.perf_counter() - t)
    return statistics.median(times)


def _percentiles(samples_s: list[float]) -> dict[str, float]:
    us = np.array(samples_s) * 1e6
    return {"p50_us": float(np.percentile(us, 50)), "p99_us": float(np.percentile(us, 99)),
            "max_us": float(us.max())}


def _clear_caches() -> None:
    pricing.settle.cache_clear()
    schedule.build_schedule.cache_clear()
    gc.collect()


def main(n: int = 100_000, seed: int = 7) -> int:
    print(f"Generating {n:,} seeded random bonds ...")
    rows = random_rows(n, seed)
    bonds = [bond_from_dict(r) for r in rows]
    report: dict = {
        "environment": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "machine": platform.machine(),
            "cpus": os.cpu_count(),
            "platform": platform.platform(),
        },
        "bonds": n,
        "seed": seed,
    }

    # 1. Compile: schedule + settlement for every bond, cold caches.
    def compile_all():
        return [settle(b, settlement_date(b, r)) for b, r in zip(bonds, rows)]

    _clear_caches()
    t = time.perf_counter()
    compile_all()
    gc_on = time.perf_counter() - t

    _clear_caches()
    gc.disable()
    t = time.perf_counter()
    settled = compile_all()
    gc_off = time.perf_counter() - t
    gc.enable()
    report["compile_cold"] = {
        "seconds_gc_on": gc_on, "seconds_gc_paused": gc_off,
        "bonds_per_s": n / gc_off,
    }
    flows = np.array([len(s.amounts) for s in settled])
    report["cash_flows"] = {"mean": float(flows.mean()), "max": int(flows.max()), "total": int(flows.sum())}

    # 2. Vectorised reprice: every bond from a yield, every yield from a price.
    yields = np.array([float(r["quote_value"]) / 100 if r["quote_type"] == "yield" else 0.065 for r in rows])
    priced = price_book(settled, yields=yields)
    cleans = priced["clean"]
    t_price = _median_time(lambda: price_book(settled, yields=yields))
    t_solve = _median_time(lambda: price_book(settled, cleans=cleans), repeat=3)
    solved = price_book(settled, cleans=cleans)
    report["reprice_vectorised"] = {
        "price_from_yield_bonds_per_s": n / t_price,
        "yield_from_price_bonds_per_s": n / t_solve,
        "solver_iterations_mean": float(solved["iterations"].mean()),
        "solver_iterations_max": int(solved["iterations"].max()),
        "max_abs_yield_roundtrip_error": float(np.nanmax(np.abs(solved["yield"] - yields))),
    }

    # 3. Scalar engine, one bond at a time (the API path).
    k = min(n, 20_000)
    lat_p, lat_y = [], []
    for sb, y, c in zip(settled[:k], yields[:k], cleans[:k]):
        t = time.perf_counter()
        analytics_at_yield(sb, y)
        lat_p.append(time.perf_counter() - t)
        t = time.perf_counter()
        analytics_from_clean(sb, c)
        lat_y.append(time.perf_counter() - t)
    report["scalar_latency"] = {"price_from_yield": _percentiles(lat_p), "yield_from_price": _percentiles(lat_y)}

    # 4. End to end: parse rows, compile, reprice, as `make run` does.
    _clear_caches()
    m = min(n, 20_000)
    t = time.perf_counter()
    price_rows(rows[:m])
    e2e = time.perf_counter() - t
    report["end_to_end_cold"] = {"rows": m, "seconds": e2e, "rows_per_s": m / e2e}

    # 5. HTTP: single-bond pricing requests through the real server.
    report["http_price_one"] = _http_latency()

    out = Path("out")
    out.mkdir(exist_ok=True)
    (out / "bench.json").write_text(json.dumps(report, indent=2))
    _print(report)
    return 0


def _http_latency(requests: int = 500) -> dict:
    from .server import Handler

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/api/price"
    body = json.dumps({
        "bond": {"coupon_pct": 7.18, "issue_date": "2023-07-24", "maturity_date": "2033-07-24",
                 "frequency": 2, "day_count": "30_360_bond_basis", "face": 10_000_000},
        "settlement_date": "2026-12-04",
        "quote": {"type": "clean_price", "value": 103.17},
    }).encode()
    samples = []
    try:
        for i in range(requests + 20):
            req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
            t = time.perf_counter()
            with urllib.request.urlopen(req) as r:
                r.read()
            if i >= 20:
                samples.append(time.perf_counter() - t)
    finally:
        httpd.shutdown()
    p = _percentiles(samples)
    return {"requests": requests, "p50_ms": p["p50_us"] / 1000, "p99_ms": p["p99_us"] / 1000}


def _print(r: dict) -> None:
    e, c, v, s = r["environment"], r["compile_cold"], r["reprice_vectorised"], r["scalar_latency"]
    print()
    print(f"Python {e['python']}, NumPy {e['numpy']}, {e['cpus']} CPU, {e['platform']}")
    print(f"{r['bonds']:,} bonds, seed {r['seed']}, {r['cash_flows']['total']:,} cash flows "
          f"(mean {r['cash_flows']['mean']:.1f}, max {r['cash_flows']['max']})")
    print()
    print("| Stage | Result |")
    print("|---|---|")
    print(f"| Compile schedules, cold, GC on | {c['seconds_gc_on']:.2f} s |")
    print(f"| Compile schedules, cold, GC paused | {c['seconds_gc_paused']:.2f} s ({c['bonds_per_s']:,.0f} bonds/s) |")
    print(f"| Vectorised price from yield | {v['price_from_yield_bonds_per_s']:,.0f} bonds/s |")
    print(f"| Vectorised yield from price | {v['yield_from_price_bonds_per_s']:,.0f} bonds/s "
          f"(mean {v['solver_iterations_mean']:.2f}, max {v['solver_iterations_max']} iterations) |")
    print(f"| Yield round-trip error, worst bond | {v['max_abs_yield_roundtrip_error']:.1e} |")
    print(f"| Scalar price from yield, p50 / p99 | {s['price_from_yield']['p50_us']:.1f} / {s['price_from_yield']['p99_us']:.1f} µs |")
    print(f"| Scalar yield from price, p50 / p99 | {s['yield_from_price']['p50_us']:.1f} / {s['yield_from_price']['p99_us']:.1f} µs |")
    ee = r["end_to_end_cold"]
    print(f"| End to end CSV rows, cold ({ee['rows']:,}) | {ee['seconds']:.2f} s ({ee['rows_per_s']:,.0f} rows/s) |")
    h = r["http_price_one"]
    print(f"| HTTP /api/price, p50 / p99 ({h['requests']} requests) | {h['p50_ms']:.2f} / {h['p99_ms']:.2f} ms |")
