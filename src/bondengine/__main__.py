"""Command line entry point.

    python -m bondengine run   --input data/sample_bonds.csv --output out/results.csv
    python -m bondengine serve --port 8000
    python -m bondengine bench --bonds 100000
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

from .service import BATCH_FIELDS, price_rows


def _fmt(v):
    return f"{v:.10g}" if isinstance(v, float) else v


def cmd_run(args: argparse.Namespace) -> int:
    with open(args.input, newline="") as fh:
        rows = list(csv.DictReader(fh))

    started = time.perf_counter()
    results = price_rows(rows)
    elapsed = time.perf_counter() - started

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=BATCH_FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in results:
            w.writerow({k: _fmt(r.get(k, "")) for k in BATCH_FIELDS})

    errors = [r for r in results if r["status"] != "ok"]
    print(f"Read {len(results):,} rows: {len(results) - len(errors):,} priced, {len(errors):,} rejected, "
          f"in {elapsed * 1000:.1f} ms ({len(results) / elapsed:,.0f} rows/s).")
    for r in errors[:10]:
        print(f"  row {r['id']}: {r['message']}")
    print(f"Results written to {out_path}")

    from .selfcheck import check_results

    failures = check_results(rows, results)
    if failures:
        print(f"INVARIANT FAILURES: {len(failures)}")
        for f in failures[:20]:
            print("  " + f)
        return 1
    print("Invariant checks on every priced row: all held.")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from .server import serve

    serve(args.host, args.port, args.verbose)
    return 0


def cmd_bench(args: argparse.Namespace) -> int:
    from .bench import main as bench_main

    return bench_main(args.bonds, args.seed)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="bondengine")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="price a CSV of bonds and verify invariants")
    r.add_argument("--input", default="data/sample_bonds.csv")
    r.add_argument("--output", default="out/results.csv")
    r.set_defaults(fn=cmd_run)

    s = sub.add_parser("serve", help="start the API and UI")
    s.add_argument("--host", default=None, help="default: $HOST or 0.0.0.0")
    s.add_argument("--port", type=int, default=None, help="default: $PORT or 8000")
    s.add_argument("--verbose", action="store_true")
    s.set_defaults(fn=cmd_serve)

    b = sub.add_parser("bench", help="throughput and latency benchmarks")
    b.add_argument("--bonds", type=int, default=100_000)
    b.add_argument("--seed", type=int, default=7)
    b.set_defaults(fn=cmd_bench)

    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
