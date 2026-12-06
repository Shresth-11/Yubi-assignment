"""HTTP API and static UI, on the standard library only.

POST /api/price    one bond, full analytics and cash-flow table
POST /api/batch    {"rows": [...]} or {"csv": "..."}; one result per row
POST /api/demand   fit price elasticity of demand from past offers
GET  /api/health   liveness/readiness probe
GET  /api/sample?n=5000   seeded random book as CSV, for the UI's demo button

Production notes
  * Config comes from the environment: PORT, HOST, MAX_BODY_MB,
    MAX_BATCH_ROWS, BATCH_CONCURRENCY, ACCESS_LOG.
  * SIGTERM stops accepting connections and lets in-flight requests finish,
    which is what container platforms send before a redeploy.
  * Static files are read once at start-up, gzipped, and served with ETags;
    fonts are cached for a year, everything else revalidates.
  * Book pricing is CPU heavy, so at most BATCH_CONCURRENCY run at once; the
    rest get 503 with Retry-After instead of queueing and timing out.
  * Every response carries a strict Content-Security-Policy and friends.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import logging
import mimetypes
import os
import signal
import sys
import threading
import time
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from . import __version__
from .errors import BondInputError, SolverError
from .service import demand_payload, price_one, price_rows
from .synthetic import random_rows

log = logging.getLogger("bondengine")

WEB_ROOT = Path(__file__).parent / "web"
MAX_BODY = int(float(os.environ.get("MAX_BODY_MB", "25")) * 1024 * 1024)
MAX_BATCH_ROWS = int(os.environ.get("MAX_BATCH_ROWS", "200000"))
BATCH_SLOTS = threading.BoundedSemaphore(int(os.environ.get("BATCH_CONCURRENCY", "2")))
STARTED = time.time()

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
        "connect-src 'self'; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
}


class Busy(Exception):
    """All batch slots are taken."""


# --------------------------------------------------------------------------- routes

def sample_csv(n: int, seed: int = 7) -> str:
    rows = random_rows(n, seed)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def _json_error(status: HTTPStatus, message: str, field: str | None = None) -> tuple[int, dict]:
    return status, {"error": {"message": message, "field": field}}


def _batch(body: dict) -> tuple[int, dict]:
    rows = body.get("rows")
    if rows is None and isinstance(body.get("csv"), str):
        rows = list(csv.DictReader(io.StringIO(body["csv"].strip())))
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        return _json_error(HTTPStatus.BAD_REQUEST, "Send 'rows' as a list of objects or 'csv' as text.")
    if len(rows) > MAX_BATCH_ROWS:
        return _json_error(HTTPStatus.BAD_REQUEST, f"A batch is limited to {MAX_BATCH_ROWS:,} rows.")
    if not BATCH_SLOTS.acquire(blocking=False):
        raise Busy
    try:
        started = time.perf_counter()
        results = price_rows(rows)
        elapsed = time.perf_counter() - started
    finally:
        BATCH_SLOTS.release()
    return HTTPStatus.OK, {
        "results": results,
        "rows": len(results),
        "errors": sum(r["status"] != "ok" for r in results),
        "elapsed_ms": elapsed * 1000.0,
    }


def handle_api(path: str, body: dict) -> tuple[int, dict]:
    """Pure function from (route, JSON body) to (status, JSON response)."""
    try:
        if path == "/api/price":
            return HTTPStatus.OK, price_one(body)
        if path == "/api/batch":
            return _batch(body)
        if path == "/api/demand":
            return HTTPStatus.OK, demand_payload(body)
    except BondInputError as exc:
        return _json_error(HTTPStatus.BAD_REQUEST, str(exc), exc.field)
    except SolverError as exc:
        return _json_error(HTTPStatus.UNPROCESSABLE_ENTITY, str(exc))
    return _json_error(HTTPStatus.NOT_FOUND, f"No endpoint at {path}.")


# --------------------------------------------------------------------------- static files

class StaticFile:
    __slots__ = ("body", "gzipped", "etag", "ctype", "cache")

    def __init__(self, path: Path):
        self.body = path.read_bytes()
        self.ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if self.ctype.startswith("text/") or self.ctype in ("application/javascript", "image/svg+xml"):
            self.ctype += "; charset=utf-8"
            self.gzipped = gzip.compress(self.body, mtime=0)
        else:
            self.gzipped = None
        self.etag = '"' + hashlib.sha256(self.body).hexdigest()[:16] + '"'
        self.cache = "public, max-age=31536000, immutable" if "/fonts/" in path.as_posix() else "no-cache"


def load_static(root: Path = WEB_ROOT) -> dict[str, StaticFile]:
    mimetypes.add_type("text/javascript", ".js")
    mimetypes.add_type("font/woff", ".woff")
    return {
        "/" + p.relative_to(root).as_posix(): StaticFile(p)
        for p in sorted(root.rglob("*"))
        if p.is_file() and not p.name.startswith(".")
    }


STATIC = load_static()


# --------------------------------------------------------------------------- handler

class Handler(BaseHTTPRequestHandler):
    server_version = f"bondengine/{__version__}"

    def version_string(self) -> str:
        return self.server_version
    timeout = 30  # seconds a client may sit idle mid-request (slowloris guard)

    def setup(self) -> None:
        super().setup()
        self._t0 = time.perf_counter()

    def log_message(self, fmt: str, *args) -> None:
        log.debug("%s %s", self.address_string(), fmt % args)

    def log_request(self, code="-", size="-") -> None:
        if os.environ.get("ACCESS_LOG", "1") != "0":
            ms = (time.perf_counter() - self._t0) * 1000
            log.info("%s %s %s %s %.1fms", self.command, self.path.split("?", 1)[0], code, size, ms)

    # -- helpers

    def _send(self, status: int, payload: bytes, content_type: str, headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _send_json(self, status: int, obj: dict, headers: dict | None = None) -> None:
        body = json.dumps(obj, allow_nan=False, default=str, separators=(",", ":")).encode()
        hdrs = {"Cache-Control": "no-store", **(headers or {})}
        if len(body) > 1024 and "gzip" in self.headers.get("Accept-Encoding", ""):
            body = gzip.compress(body, compresslevel=5, mtime=0)
            hdrs["Content-Encoding"] = "gzip"
            hdrs["Vary"] = "Accept-Encoding"
        self._send(status, body, "application/json", hdrs)

    def _fail(self, exc: BaseException) -> None:
        log.error("unhandled error on %s %s\n%s", self.command, self.path, "".join(traceback.format_exception(exc)))
        self._send_json(*_json_error(HTTPStatus.INTERNAL_SERVER_ERROR, "Internal error. It has been logged."))

    # -- verbs

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        try:
            self._get()
        except Exception as exc:  # noqa: BLE001 - last line of defence
            self._fail(exc)

    def _get(self) -> None:
        path, _, query = self.path.partition("?")
        if path == "/api/health":
            return self._send_json(HTTPStatus.OK, {
                "status": "ok", "version": __version__, "uptime_s": round(time.time() - STARTED, 1),
            })
        if path == "/api/sample":
            try:
                n = min(max(int(parse_qs(query).get("n", ["5000"])[0]), 1), 50_000)
            except ValueError:
                n = 5000
            return self._send(HTTPStatus.OK, sample_csv(n).encode(), "text/csv; charset=utf-8",
                              {"Cache-Control": "no-store"})

        f = STATIC.get("/index.html" if path == "/" else path)
        if f is None:
            return self._send_json(*_json_error(HTTPStatus.NOT_FOUND, "Not found."))
        headers = {"ETag": f.etag, "Cache-Control": f.cache}
        if self.headers.get("If-None-Match") == f.etag:
            return self._send(HTTPStatus.NOT_MODIFIED, b"", f.ctype, headers)
        if f.gzipped is not None and "gzip" in self.headers.get("Accept-Encoding", ""):
            headers.update({"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
            return self._send(HTTPStatus.OK, f.gzipped, f.ctype, headers)
        self._send(HTTPStatus.OK, f.body, f.ctype, headers)

    def do_POST(self) -> None:
        try:
            self._post()
        except Exception as exc:  # noqa: BLE001
            self._fail(exc)

    def _post(self) -> None:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            return self._send_json(*_json_error(HTTPStatus.LENGTH_REQUIRED, "Content-Length is required."))
        try:
            length = int(raw_len)
        except ValueError:
            return self._send_json(*_json_error(HTTPStatus.BAD_REQUEST, "Bad Content-Length."))
        if length < 0 or length > MAX_BODY:
            return self._send_json(*_json_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Request body is too large."))
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._send_json(*_json_error(HTTPStatus.BAD_REQUEST, "Body must be a JSON object."))

        try:
            status, payload = handle_api(self.path.split("?", 1)[0], body)
        except Busy:
            return self._send_json(*_json_error(HTTPStatus.SERVICE_UNAVAILABLE, "Busy pricing other books. Retry shortly."),
                                   headers={"Retry-After": "2"})
        try:
            self._send_json(status, payload)
        except ValueError:  # NaN/inf leaked into a result: never send invalid JSON
            self._fail(ValueError(f"non-finite number in response to {self.path}"))


class Server(ThreadingHTTPServer):
    # Non-daemon threads + block_on_close: server_close() waits for requests
    # already being handled, so a redeploy never cuts a response in half.
    daemon_threads = False
    block_on_close = True
    request_queue_size = 128


# --------------------------------------------------------------------------- entry point

def serve(host: str | None = None, port: int | None = None, verbose: bool = False) -> None:
    logging.basicConfig(
        stream=sys.stdout,
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    host = host or os.environ.get("HOST", "0.0.0.0")
    port = port or int(os.environ.get("PORT", "8000"))
    httpd = Server((host, port), Handler)

    def stop(signum, _frame):
        log.info("received %s, draining and shutting down", signal.Signals(signum).name)
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    log.info("bondcalc %s listening on http://%s:%d", __version__, host, port)
    try:
        httpd.serve_forever(poll_interval=0.25)
    finally:
        httpd.server_close()
        log.info("stopped")
