"""Vectorised book pricing: parity with the scalar engine and error isolation."""

import random

import numpy as np
import pytest

from bondengine.batch import price_book
from bondengine.instrument import bond_from_dict
from bondengine.pricing import analytics_at_yield, analytics_from_clean, settle
from bondengine.selfcheck import check_results
from bondengine.service import price_rows, settlement_date
from bondengine.synthetic import random_rows


@pytest.fixture(scope="module")
def book():
    rows = random_rows(3000, seed=11)
    return rows, price_rows(rows)


def test_every_row_prices_and_passes_the_invariant_checks(book):
    rows, results = book
    assert all(r["status"] == "ok" for r in results)
    assert check_results(rows, results) == []


def test_numerical_parity_with_scalar_engine(book):
    rows, results = book
    worst_price = worst_yield = 0.0
    for row, res in zip(rows, results):
        bond = bond_from_dict(row)
        sb = settle(bond, settlement_date(bond, row))
        if row["quote_type"] == "yield":
            a = analytics_at_yield(sb, float(row["quote_value"]) / 100)
        else:
            a = analytics_from_clean(sb, float(row["quote_value"]))
        worst_price = max(worst_price, abs(a.clean - res["clean_price"]))
        worst_yield = max(worst_yield, abs(a.yield_ * 100 - res["yield_pct"]))
        assert res["dv01"] == pytest.approx(a.dv01, rel=1e-10)
        assert res["convexity"] == pytest.approx(a.convexity, rel=1e-10)
    assert worst_price < 1e-10
    assert worst_yield < 1e-10


def test_results_do_not_depend_on_chunk_size_or_input_order():
    rows = random_rows(500, seed=3)
    settled = [settle(bond_from_dict(r), settlement_date(bond_from_dict(r), r)) for r in rows]
    cleans = np.array([float(r["quote_value"]) if r["quote_type"] == "clean_price" else np.nan for r in rows])
    yields = np.array([float(r["quote_value"]) / 100 if r["quote_type"] == "yield" else np.nan for r in rows])

    whole = price_book(settled, yields=yields, cleans=cleans)
    tiny = price_book(settled, yields=yields, cleans=cleans, chunk=7)
    np.testing.assert_allclose(whole["clean"], tiny["clean"], rtol=0, atol=1e-11)
    np.testing.assert_allclose(whole["yield"], tiny["yield"], rtol=0, atol=1e-13)

    perm = np.random.default_rng(0).permutation(len(rows))
    shuffled = price_book([settled[i] for i in perm], yields=yields[perm], cleans=cleans[perm])
    np.testing.assert_allclose(shuffled["clean"], whole["clean"][perm], rtol=0, atol=1e-11)


def test_one_bad_row_never_poisons_the_book():
    good = random_rows(50, seed=5)
    bad = [
        dict(good[0], id="bad-date", maturity_date="2031-02-30"),
        dict(good[1], id="bad-price", quote_type="clean_price", quote_value="-4"),
        dict(good[2], id="after-maturity", settlement_date="2099-01-01"),
        dict(good[3], id="bad-convention", day_count="ACT/366"),
        dict(good[4], id="absurd-price", quote_type="clean_price", quote_value="1e9"),
        dict(good[5], id="no-quote", quote_type="", quote_value="1"),
        dict(good[6], id="yield-too-negative", quote_type="yield", quote_value="-250"),
    ]
    mixed = good[:25] + bad + good[25:]
    results = {r["id"]: r for r in price_rows(mixed)}
    clean_run = {r["id"]: r for r in price_rows(good)}

    for b in bad:
        assert results[b["id"]]["status"] == "error", b["id"]
        assert results[b["id"]]["message"]
    for gid, expected in clean_run.items():
        assert results[gid]["clean_price"] == expected["clean_price"]


def test_rows_are_returned_in_input_order():
    rows = random_rows(40, seed=9)
    assert [r["id"] for r in price_rows(rows)] == [r["id"] for r in rows]


@pytest.mark.parametrize("seed", range(3))
def test_random_books_with_every_convention(seed):
    rng = random.Random(seed)
    rows = random_rows(rng.randint(200, 800), seed=100 + seed)
    results = price_rows(rows)
    assert check_results(rows, results) == []
