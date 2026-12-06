# Problem 1: High-Precision Bond Pricing Engine

- **Candidate Name:** Shresth Jaiswal
- **Institution & Roll Identifier:** VIT Bhopal University | 23BSA10090
- **GitHub Repository Link:** https://github.com/Shresth-11/Yubi-assignment.git
- **Live Deployment Link:** https://bondcalc-vzdf.onrender.com
- **Target Commit Hash:** `ae1a06629a4b87a0b5f45d7e7c345cc210240995` *(frozen code & report SHA; this final commit adds only this reference)*

## 1. Problem Definition

Given a bond term sheet, settlement date, and one market input, return clean/dirty price, accrued interest, yield, Z-spread, cash flows, and risk deterministically. It respects real market conventions, scales to large CSV books while isolating invalid rows, and covers two views of price elasticity: price sensitivity to yield, and investor demand elasticity to offer price.

## 2. Solution Approach with Use Case

1. Pick a preset or enter a term sheet; results update live as you type.
2. Enter yield, clean price, or Z-spread; the other two solve automatically.
3. Inspect each payment, its present value, and settlement amount.
4. Upload a CSV book; bad rows return field reasons while valid rows still price.
5. Enter past offer tranches in Demand to compute elasticity and the yield clearing a target amount.

Trade-offs:
- **Stdlib + NumPy only:** Deterministic, minimal builds without external web dependencies.
- **Compile once, reprice many:** Schedules are cached, so market moves rerun only vectorised math.
- **`float64` over `Decimal`:** Enables fast NumPy vectorisation; rounding happens only on display.

## 3. User Interface Design

A single-page UI (`bondcalc`) with zero build step. Yield, clean price, and Z-spread sit side by side with 1 bp arrow-key nudging. An interactive SVG chart displays each cash flow's present value, marking accrued and ex-coupon periods, with inline validation errors.

## 4. System Architecture & Technical Approach

Pipeline: `Bond -> build_schedule (cached) -> settle (cached) -> scalar / batch / curve`.

- **Pricing & Yield:** ICMA street convention (`dirty = sum CF_k * (1 + y/f)^(-t_k)`), rolling dates backward from maturity to avoid EOM drift, with stubs measured against notional periods.
- **Solver:** Bracketed Newton's method with bisection fallback. Monotonicity and convexity guarantee a unique root.
- **Curves:** Bootstraps par yields on the coupon grid; solves Z-spread with the same bracketed solver.
- **Batch:** Groups settled bonds by cash-flow length into padded NumPy chunks using the exact scalar math.
- **Demand:** Log-log OLS (`ln Q = a + e * ln P`) with a 95% confidence interval.

## 5. Invariants, Concurrency & Edge Conditions

Covered by 239 `pytest` cases plus `selfcheck.py` post-run checks on every `make run` row:
- Matches Excel `PRICE`/`YIELD` and ISDA Act/Act examples.
- Prices at par when yield equals coupon on coupon dates across all 7 day counts and 4 frequencies, matching closed-form annuities.
- Yield round-trips within `3.5e-11`; `dirty = clean + accrued`; convexity and finite-difference risk parity hold.
- No dirty-price jump across coupon dates; ex-coupon trades deduct the exact discounted coupon.
- Scalar and batch agree within `1e-10`; output is bit-identical across hash seeds.
- Edge cases: negative yields, 100-year monthly bonds, T-1 settlement, leap days, stubs, holidays, and isolated bad CSV rows.

## 6. Empirical Benchmarks & Performance Metrics

Measured via `python -m bondengine bench --bonds 100000` (Python 3.12.6, NumPy 2.1.2, 16-CPU Windows 11, 100,000 seeded bonds, seed 7, 3,756,627 cash flows, mean 37.6):

| Stage | Result |
|---|---|
| Cold compile (GC on / paused) | 13.47 s / 10.95 s (9,136 bonds/s) |
| Vectorised price from yield | 119,422 bonds/s |
| Vectorised yield from price | 62,012 bonds/s (mean 3.74, max 9 iters) |
| Worst yield round-trip error | 3.5e-11 |
| Scalar price / yield p50 (p99) | 7.9 / 32.5 µs (172.8 / 986.9 µs) |
| Cold CSV end-to-end (20k rows) | 3.26 s (6,134 rows/s) |
| HTTP `/api/price` p50 / p99 (500 reqs) | 2.15 / 3.31 ms |

## 7. Trade-Off Analysis & Scalability Limits

- **At 10x (1M bonds):** Single-threaded schedule compilation takes ~110 s and padded arrays use ~0.6 GB RAM. Remediation: multiprocess compile sharding, persisted compiled arrays, and streamed CSV chunks.
- **HTTP Concurrency:** `ThreadingHTTPServer` is GIL-bound; scale horizontally with multi-worker processes behind a reverse proxy.
- **Scope:** Covers fixed and zero-coupon bonds; floating, callable, amortising structures and bundled holiday calendars are excluded.

## 8. AI Assistance Audit Log

Used Claude (Anthropic) for initial drafting and Gemini/Antigravity for deployment/verification; I reviewed and tested all code.
- **Solver tolerance bug:** Early AI code used an absolute price tolerance (`1e-12`). A property test (30-year bond at 150% yield, price ~`1e-10`) stopped early at 115%. Fixed both solvers with relative price tolerance and step-size stopping.
- **Reference & benchmark audit:** Caught an impossible AI-quoted Excel `YIELD` value (`0.065000069`, violating 5-decimal price rounding bounds near `1e-8`; doc value is `6.5%`) and replaced stale benchmark metadata with a verified run.
