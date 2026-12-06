# Problem 1: High-Precision Bond Pricing Engine

**Candidate Name:** Shresth Jaiswal
**Institution & Roll Identifier:** VIT Bhopal University | 23BSA10090
**GitHub Repository Link:** https://github.com/Shresth-11/Yubi-assignment.git
**Live Deployment Link:** https://bondcalc-vzdf.onrender.com
**Target Commit Hash:** `<fill in after final push>`

## 1. Problem definition

From a term sheet, settlement date and one market input, return clean and dirty price, accrued interest, yield and risk the same way every time. It respects real conventions, scales to whole books and rejects bad input with a reason. I read "price elasticity" two ways and built both: elasticity of price to yield, and of investor demand to offer price.

## 2. Solution approach

1. Pick a preset or type a term sheet. The figures update as you type.
2. Enter a yield, clean price or Z-spread. The other two follow.
3. See each payment, its present value and the settlement amount.
4. Upload a CSV book. Bad rows return reasons while the rest still price.
5. Enter past offers to get the demand elasticity and the yield that places a target amount.

Trade-offs:
- **Standard library and NumPy only:** reproducible builds, at the cost of a hand-written HTTP server.
- **Compile once, reprice many:** schedules are cached, so market moves rerun only vectorised maths.
- **float64, not Decimal:** deterministic and far faster. Rounding happens only at display.

## 3. User interface

A dense single page, no build step. Yield, clean price and Z-spread sit side by side: type in one and the others are solved; arrow keys nudge by 1 bp. A cash-flow chart shows each payment's present value, with accrued and ex-coupon periods marked. Errors appear under the offending field.

## 4. System architecture and technical approach

`Bond → build_schedule (cached) → settle (cached) → scalar or vectorised pricing`.

- **Yield:** ICMA street convention, dirty = Σ CFₖ(1+y/f)^(−tₖ), with tₖ in coupon periods and stubs measured against notional regular periods.
- **Solver:** Newton's method inside a shrinking bracket, falling back to bisection. Price is strictly decreasing and convex in yield, so the root is unique and convergence is guaranteed.
- **Curves:** par yields are bootstrapped on the coupon grid. Z-spread is solved the same way as yield.
- **Batch:** bonds are sorted by cash-flow count and chunked, using the same algorithm as the scalar path.
- **Demand:** log-log OLS with a 95% interval.

## 5. Invariants, concurrency and edge conditions

Covered by 239 tests; `make run` re-checks every priced row.
- Matches Excel's PRICE and YIELD examples and the ISDA Act/Act examples.
- A bond prices at par at its coupon yield on a coupon date, for all 7 day counts and 4 frequencies. Results match the annuity closed form.
- Yield → price → yield round-trips within 1e-11. Price is decreasing and convex in yield. Dirty = clean + accrued. Risk numbers match finite differences.
- No jump in dirty price across a coupon date. Trading ex-coupon removes exactly the discounted coupon.
- Batch and scalar agree within 1e-10. Output is bit-identical across processes and hash seeds.
- Edge cases: negative yields, a 100-year monthly bond, settlement a day before maturity, leap days, stubs, holidays, impossible dates and prices, each bad row isolated.

## 6. Empirical benchmarks

Python 3.13.18 and NumPy 2.5.3 on 2 vCPU (Linux x86_64), with 100,000 seeded bonds across all conventions and 3.76M cash flows (`make bench`).

| Stage | Result |
|---|---|
| Cold compile | 6.5 s (15,300 bonds/s); 15.1 s with GC on |
| Vectorised price from yield | 237,000 bonds/s |
| Vectorised yield from price | 169,000 bonds/s, 3.7 iterations on average |
| Scalar price / yield, p50 | 4.8 / 18.6 µs |
| HTTP `/api/price`, p50 / p99 | 0.82 / 1.47 ms |
| Worst yield round-trip error | 3.5e-11 |

## 7. Trade-off analysis and scalability limits

- **At 10× (1M bonds):** cold compile becomes about 65 s of single-threaded Python, and padded arrays reach about 0.6 GB. Fix: a sharded process pool for compile, persisted compiled arrays, and streamed chunks.
- `ThreadingHTTPServer` is limited by the GIL. In production, run one worker per core; the engine is pure, so it scales horizontally.
- Not covered: floating-rate, callable and amortising bonds, and built-in holiday calendars (holidays are passed in as data).

## 8. AI assistance audit log

Claude (Anthropic) drafted code, tests and documentation; I reviewed and verified all of it.
- **Flawed logic:** the first solver stopped at an absolute price error below 1e-12. A property test (a 30-year bond at a 150% yield) found it returning 115%, because the whole price was only about 1e-10. I fixed both solvers with a relative tolerance and a step-size stop.
- **Wrong assumption:** the AI quoted Excel's YIELD example result as 0.065000069. The price's 5-decimal rounding bounds the error near 1e-8, so that value was impossible. Excel's documentation shows 6.5%.
