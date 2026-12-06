# Bond pricing engine

Problem 1, High-Precision Bond Pricing Engine. A deterministic engine for fixed-coupon and zero-coupon bonds: term-sheet conventions, day counts, coupon schedules, price and yield in both directions, risk, curve pricing with Z-spread, and price elasticity of demand. It prices a 100,000-bond book in under a second once schedules are compiled, and ships as one container serving an HTTP API and a browser UI (bondcalc).

## Run it

```bash
make run
```

This builds the Docker image and runs the full test suite inside the build, so the image only exists if every test passes. It then prices `data/sample_bonds.csv` (5,000 bonds) and re-checks every priced row against the scalar engine. On a laptop it takes well under 3 minutes, most of it the image build. The pricing step itself takes about a second.

| Command | What it does |
|---|---|
| `make run` | Build, test and price the sample book |
| `make run INPUT=data/your_file.csv` | The same, on your own CSV placed in `data/` |
| `make ui` | Run the container as it would be deployed: UI and API at http://localhost:8000 |
| `make test` | Run the test suite in the container |
| `make bench` | Throughput and latency benchmarks on 100,000 seeded bonds |
| `make adversarial` | Price a file of deliberately broken rows and show how each one is rejected |

Without Docker (Python 3.11 or newer):

```bash
make venv
make local-run      # or local-test, local-ui, local-bench
```

## Deploy

The image's default command serves the UI and API on `$PORT` (8000 if unset), so it runs unchanged on any container host.

**Render** (free tier): push to GitHub, then New > Blueprint > pick the repo. `render.yaml` sets the Docker runtime and health check.
**Railway, Fly.io, Cloud Run, a VM**: point the platform at the Dockerfile; nothing else is needed.

```bash
docker build -t bondcalc .
docker run -p 8000:8000 bondcalc            # same thing, locally
```

| Variable | Default | Meaning |
|---|---|---|
| `PORT`, `HOST` | `8000`, `0.0.0.0` | where to listen |
| `BATCH_CONCURRENCY` | `2` | book requests priced at once; extra ones get 503 + `Retry-After` |
| `MAX_BATCH_ROWS` | `200000` | rows per book request |
| `MAX_BODY_MB` | `25` | request body limit |
| `ACCESS_LOG` | `1` | one log line per request to stdout; `0` to silence |

What production gets: `GET /api/health` for probes (also wired into the Docker `HEALTHCHECK`), graceful shutdown on SIGTERM (in-flight requests finish), a non-root user, a strict Content-Security-Policy and related headers, gzip and ETags for static files, a 30 s idle timeout per connection, and a generic 500 that logs the traceback without leaking it. GitHub Actions (`.github/workflows/ci.yml`) runs the tests on Python 3.12.8 with the pinned requirements, prices the sample book, builds the image and smoke-tests the running container.

## How a price is made

```
term sheet ──► schedule ──► settle(bond, date) ──► price / yield / risk
 (Bond)        build_schedule   SettledBond          scalar: pricing.py
               cached per bond  cached per           book:   batch.py (NumPy)
                                (bond, date)         curve:  curve.py
```

1. **Bond** (`instrument.py`) is an immutable, hashable term sheet. Validation runs on construction, so an invalid bond can never reach the maths.
2. **Schedule** (`schedule.py`) rolls coupon dates backward from maturity. Each date is computed directly from maturity, so a 31st never drifts to a 30th. It applies the end-of-month rule and handles short and long first coupons. Payment dates are moved for weekends and holidays; accrual dates are not.
3. **Settle** (`pricing.py`) freezes everything that does not depend on the market: accrued interest (negative when trading ex-coupon), the remaining cash flows, and each flow's discount exponent in coupon periods. The result is cached.
4. **Price ↔ yield**. Dirty price = Σ CFₖ (1 + y/f)^(−tₖ). Yield is solved with Newton's method inside a bracket that shrinks every step, falling back to bisection, so convergence is guaranteed. A typical solve takes about 4 iterations.
5. **Book pricing** (`batch.py`) packs settled bonds into padded NumPy arrays, sorted by length and chunked, then prices or solves every bond at once with the same algorithm as the scalar path. The two paths agree to 1e-10.
6. **Curve** (`curve.py`): a zero curve, or par yields bootstrapped into one; prices on adjusted payment dates; Z-spread solved the same way as yield.
7. **Demand** (`demand.py`) fits ln Q = a + e·ln P to past offers. It reports the elasticity *e* with a 95% interval, and the price, and so the yield, that clears a target amount.

## Layout

```
src/bondengine/
  dates.py        month rolls, business-day calendars and conventions
  daycount.py     ACT/365F, ACT/360, ACT/ACT ISDA and ICMA, 30/360 US, Bond Basis, 30E/360
  instrument.py   Bond term sheet, validation, parsing
  schedule.py     coupon periods, stubs, notional reference periods
  pricing.py      settlement, accrued, price and yield, duration, convexity, DV01
  curve.py        zero curve, par bootstrap, Z-spread
  demand.py       price elasticity of demand
  batch.py        vectorised book pricing
  service.py      request handling shared by API and CLI
  server.py       standard-library HTTP server: API, static UI, limits, shutdown
  selfcheck.py    invariants re-checked on every row after `run`
  bench.py        benchmarks
  web/            UI: plain HTML, CSS and JS modules, no build step
tests/            unit, edge-case, invariant, parity, API, server and determinism tests
render.yaml       Render blueprint;  .github/workflows/ci.yml  CI
data/             sample book and adversarial rows (tools/make_sample_data.py regenerates them)
```

## CSV input

One row per bond. Dates are `YYYY-MM-DD`, and coupon and yield are in percent.

| Column | Required | Values |
|---|---|---|
| `id` | no | any text |
| `coupon_pct` | yes | `7.18`; `0` for a zero-coupon bond |
| `issue_date`, `maturity_date` | yes | dates |
| `frequency` | no, default 2 | 1, 2, 4 or 12 (for zeros, the compounding frequency) |
| `day_count` | no, default `30_360_us` | `act_365f`, `act_360`, `act_act_isda`, `act_act_icma`, `30_360_us`, `30_360_bond_basis`, `30e_360` (common spellings such as `ACT/365F` also work) |
| `business_day_convention` | no, default `following` | `following`, `modified_following`, `preceding`, `modified_preceding`, `unadjusted` |
| `coupon_basis` | no, default `fixed` | `fixed`: equal coupons; `accrual`: coupon = rate × day-count fraction |
| `ex_coupon_days` | no, default 0 | calendar days before a coupon date that the bond trades ex |
| `redemption`, `face` | no, default 100 | redemption per 100; face value held |
| `first_coupon_date` | no | for a long or short first coupon on the maturity cycle |
| `holidays` | no | space-separated dates |
| `settlement_date` | yes, or `trade_date` + `settlement_days` | |
| `quote_type`, `quote_value` | yes | `yield` (percent) or `clean_price` (per 100) |

A row that fails validation or cannot be solved is reported with a reason. It never stops the rest of the book.

## API

| Endpoint | Body |
|---|---|
| `POST /api/price` | `{"bond": {...}, "settlement_date": "2026-12-04", "quote": {"type": "yield" \| "clean_price" \| "z_spread", "value": 6.85}, "curve": {"type": "par" \| "zero", "tenors": [...], "rates_pct": [...]}}`. The curve is optional, unless pricing from a Z-spread. |
| `POST /api/batch` | `{"rows": [...]}` or `{"csv": "..."}` |
| `POST /api/demand` | `{"observations": [{"price": 99.5, "amount": 860}, ...], "target_amount": 900, "bond": {...}, "settlement_date": "..."}` |
| `GET /api/health`, `GET /api/sample?n=5000` | |

Invalid input returns 400 with `{"error": {"field", "message"}}`. A valid input that has no solution in range, such as a price implying a yield above 1000%, returns 422.
