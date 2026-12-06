"""Production behaviour of the HTTP server: headers, caching, limits, failure
handling, $PORT and graceful shutdown."""

import gzip
import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from bondengine import server
from bondengine.server import Handler, Server

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def addr():
    httpd = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address
    httpd.shutdown()
    httpd.server_close()


def request(addr, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection(*addr, timeout=10)
    conn.request(method, path, body=body, headers=headers or {})
    r = conn.getresponse()
    data = r.read()
    conn.close()
    return r, data


def test_security_headers_on_pages_and_api(addr):
    for path in ("/", "/api/health"):
        r, _ = request(addr, "GET", path)
        assert r.getheader("X-Content-Type-Options") == "nosniff"
        assert r.getheader("X-Frame-Options") == "DENY"
        assert "default-src 'self'" in r.getheader("Content-Security-Policy")


def test_static_files_are_gzipped_and_revalidate_with_etag(addr):
    r, body = request(addr, "GET", "/app.js", headers={"Accept-Encoding": "gzip"})
    assert r.status == 200 and r.getheader("Content-Encoding") == "gzip"
    assert b"import" in gzip.decompress(body)
    etag = r.getheader("ETag")
    r2, body2 = request(addr, "GET", "/app.js", headers={"If-None-Match": etag})
    assert r2.status == 304 and body2 == b""


def test_fonts_are_cached_for_a_year(addr):
    r, _ = request(addr, "GET", "/fonts/fira-sans-400.woff")
    assert r.status == 200 and "immutable" in r.getheader("Cache-Control")


def test_api_responses_are_not_cached(addr):
    r, _ = request(addr, "GET", "/api/health")
    assert r.getheader("Cache-Control") == "no-store"


def test_head_has_headers_but_no_body(addr):
    r, body = request(addr, "HEAD", "/api/health")
    assert r.status == 200 and body == b"" and int(r.getheader("Content-Length")) > 0


def test_post_without_length_is_refused(addr):
    conn = http.client.HTTPConnection(*addr, timeout=10)
    conn.putrequest("POST", "/api/price")
    conn.putheader("Content-Type", "application/json")
    conn.endheaders()
    assert conn.getresponse().status == 411
    conn.close()


def test_oversized_body_is_refused_before_reading(addr):
    r, _ = request(addr, "POST", "/api/price", body=b"{}",
                   headers={"Content-Length": str(server.MAX_BODY + 1)})
    assert r.status == 413


def test_batch_returns_503_when_all_slots_are_busy(addr):
    taken = []
    while server.BATCH_SLOTS.acquire(blocking=False):
        taken.append(1)
    try:
        r, body = request(addr, "POST", "/api/batch", body=json.dumps({"rows": []}),
                          headers={"Content-Type": "application/json"})
        assert r.status == 503 and r.getheader("Retry-After") == "2"
    finally:
        for _ in taken:
            server.BATCH_SLOTS.release()
    r, _ = request(addr, "POST", "/api/batch", body=json.dumps({"rows": []}))
    assert r.status == 200


def test_unexpected_errors_become_a_generic_500(addr, monkeypatch):
    def boom(_body):
        raise RuntimeError("secret internals")

    monkeypatch.setattr(server, "price_one", boom)
    r, body = request(addr, "POST", "/api/price", body=b"{}")
    assert r.status == 500
    assert b"secret" not in body and json.loads(body)["error"]["message"]


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_reads_port_from_env_and_drains_on_sigterm():
    port = _free_port()
    env = dict(os.environ, PORT=str(port), HOST="127.0.0.1", PYTHONPATH=str(ROOT / "src"))
    proc = subprocess.Popen([sys.executable, "-m", "bondengine", "serve"], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        for _ in range(50):
            try:
                r, _ = request(("127.0.0.1", port), "GET", "/api/health")
                if r.status == 200:
                    break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("server did not come up")
        proc.send_signal(signal.SIGTERM)
        out, _ = proc.communicate(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0
    assert b"SIGTERM" in out and b"stopped" in out
