"""HTTP API: contract, validation errors and a live round trip."""

import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from bondengine.server import Handler, handle_api

ROOT = Path(__file__).resolve().parents[1]

GSEC = {
    "coupon_pct": 7.18, "issue_date": "2023-07-24", "maturity_date": "2033-07-24",
    "frequency": 2, "day_count": "30_360_us", "face": 1_000_000,
}


def price_request(**over):
    body = {"bond": dict(GSEC), "settlement_date": "2026-12-04", "quote": {"type": "yield", "value": 6.85}}
    body.update(over)
    return body


def test_price_endpoint_returns_full_analytics():
    status, out = handle_api("/api/price", price_request())
    assert status == 200
    assert out["clean_price"] > 100  # coupon above yield
    assert out["dirty_price"] == pytest.approx(out["clean_price"] + out["accrued"])
    assert out["settlement_amount"] == pytest.approx(out["dirty_price"] * 10_000)
    assert len(out["cashflows"]) == 14
    assert sum(cf["present_value"] for cf in out["cashflows"]) == pytest.approx(out["settlement_amount"], rel=1e-12)
    assert len(out["price_yield_curve"]) == 61


def test_price_from_clean_and_from_z_spread_agree():
    curve = {"type": "par", "tenors": [1, 2, 5, 10], "rates_pct": [6.5, 6.6, 6.75, 6.9]}
    _, by_clean = handle_api("/api/price", price_request(quote={"type": "clean_price", "value": 101.25}, curve=curve))
    z = by_clean["curve"]["z_spread_bp"]
    _, by_z = handle_api("/api/price", price_request(quote={"type": "z_spread", "value": z}, curve=curve))
    assert by_z["clean_price"] == pytest.approx(101.25, abs=1e-9)
    assert by_z["yield_pct"] == pytest.approx(by_clean["yield_pct"], abs=1e-10)


def test_trade_date_and_settlement_lag():
    body = price_request()
    del body["settlement_date"]
    body.update(trade_date="2026-12-04", settlement_days=1)  # Friday -> Monday
    _, out = handle_api("/api/price", body)
    assert out["settlement_date"] == "2026-12-07"


@pytest.mark.parametrize("mutate, field", [
    (lambda b: b["bond"].update(maturity_date="2033-13-01"), "maturity_date"),
    (lambda b: b["bond"].pop("coupon_pct"), "coupon_pct"),
    (lambda b: b["bond"].update(frequency=2.5), "frequency"),
    (lambda b: b.update(quote={"type": "ytm", "value": 7}), "quote"),
    (lambda b: b.update(quote={"type": "yield", "value": "abc"}), "quote"),
    (lambda b: b.update(quote={"type": "z_spread", "value": 40}), "curve"),
    (lambda b: b.update(settlement_date="2040-01-01"), "settlement_date"),
])
def test_validation_errors_name_the_field(mutate, field):
    body = price_request()
    mutate(body)
    status, out = handle_api("/api/price", body)
    assert status == 400
    assert out["error"]["field"] == field
    assert out["error"]["message"]


def test_unsolvable_price_is_422():
    status, out = handle_api("/api/price", price_request(quote={"type": "clean_price", "value": 0.0001}))
    assert status == 422 and "1000%" in out["error"]["message"]


def test_batch_accepts_csv_text():
    csv_text = (
        "id,coupon_pct,issue_date,maturity_date,frequency,day_count,settlement_date,quote_type,quote_value\n"
        "A,7.18,2023-07-24,2033-07-24,2,30_360_us,2026-12-04,yield,6.85\n"
        "B,8.5,2024-01-15,2029-01-15,1,act_act_icma,2026-12-04,clean_price,101.4\n"
        "C,8.5,2024-01-15,2029-01-15,1,act_act_icma,2031-12-04,clean_price,101.4\n"
    )
    status, out = handle_api("/api/batch", {"csv": csv_text})
    assert status == 200 and out["rows"] == 3 and out["errors"] == 1
    assert out["results"][2]["status"] == "error"


def test_demand_endpoint_gives_clearing_yield():
    body = {
        "observations": [{"price": p, "amount": 1200 * (p / 100) ** -6} for p in (98, 99, 100, 101, 102)],
        "target_amount": 1500,
        "bond": GSEC, "settlement_date": "2026-12-04",
    }
    status, out = handle_api("/api/demand", body)
    assert status == 200
    assert out["elasticity"] == pytest.approx(-6, abs=1e-9)
    assert out["clearing_price"] < 100 and out["clearing_yield_pct"] > 7.18


def test_unknown_route():
    assert handle_api("/api/nope", {})[0] == 404


@pytest.fixture(scope="module")
def live_server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def _get(url):
    with urllib.request.urlopen(url, timeout=5) as r:
        return r.status, r.headers.get("Content-Type"), r.read()


def test_live_server_serves_ui_and_api(live_server):
    status, ctype, body = _get(live_server + "/")
    assert status == 200 and "text/html" in ctype and b"<html" in body
    status, _, body = _get(live_server + "/api/health")
    assert json.loads(body)["status"] == "ok"

    req = urllib.request.Request(live_server + "/api/price", data=json.dumps(price_request()).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        assert json.loads(r.read())["yield_pct"] == pytest.approx(6.85)


def test_sample_book_endpoint_returns_priceable_csv(live_server):
    status, ctype, body = _get(live_server + "/api/sample?n=25")
    assert status == 200 and "text/csv" in ctype
    code, out = handle_api("/api/batch", {"csv": body.decode()})
    assert code == 200 and out["rows"] == 25 and out["errors"] == 0


def test_live_server_rejects_bad_json_and_path_traversal(live_server):
    req = urllib.request.Request(live_server + "/api/price", data=b"[1,2", headers={"Content-Type": "application/json"})
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(req, timeout=5)
    assert err.value.code == 400
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(live_server + "/../../pyproject.toml", timeout=5)
    assert err.value.code == 404


# --------------------------------------------------------------------------- determinism

_SCRIPT = """
import json, sys
sys.path.insert(0, 'src')
from bondengine.service import price_one, price_rows
from bondengine.synthetic import random_rows
one = price_one({"bond": %r, "settlement_date": "2026-12-04", "quote": {"type": "clean_price", "value": 101.37}})
book = price_rows(random_rows(400, seed=21))
print(json.dumps([one, book], sort_keys=True))
""" % (GSEC,)


def test_output_is_bit_identical_across_processes_and_hash_seeds():
    outputs = set()
    for seed in ("0", "1", "12345"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        out = subprocess.run([sys.executable, "-c", _SCRIPT], cwd=ROOT, env=env, capture_output=True, check=True)
        outputs.add(out.stdout)
    assert len(outputs) == 1
