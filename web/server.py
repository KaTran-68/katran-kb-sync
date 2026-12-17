"""Minimal OptiBot chat widget: static page + JSON endpoint, standard library only.

    python web/server.py            # http://localhost:8000
    PORT=9000 python web/server.py

POST /api/chat {"question": "..."} -> {"answer": "...", "sources": [{"title", "url"}], "model": "..."}
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))

from dotenv import load_dotenv  # noqa: E402

from ask import ModelsBusy, answer, clean_history  # noqa: E402

log = logging.getLogger("web")
MAX_QUESTION_CHARS = 1000
MAX_BODY_BYTES = 64 * 1024   # question plus a few earlier turns


class Handler(BaseHTTPRequestHandler):
    server_version = "optibot-mini"

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: dict) -> None:
        self._send(status, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802
        if self.path in ("/", "/index.html"):
            self._send(200, (ROOT / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/healthz":
            self._json(200, {"ok": True})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/api/chat":
            return self._json(404, {"error": "not found"})
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY_BYTES:
            return self._json(413 if length else 400, {"error": "empty or oversized request"})
        try:
            body = json.loads(self.rfile.read(length))
            question = str(body.get("question", "")).strip()
            history = clean_history(body.get("history"))
        except (json.JSONDecodeError, AttributeError):
            return self._json(400, {"error": "body must be JSON: {\"question\": \"...\"}"})
        except ValueError as exc:
            return self._json(400, {"error": str(exc)})
        if not question or len(question) > MAX_QUESTION_CHARS:
            return self._json(400, {"error": f"question must be 1-{MAX_QUESTION_CHARS} characters"})

        started = time.monotonic()
        try:
            result = answer(question, history)
        except ModelsBusy as exc:  # free model tier overloaded: tell the UI instead of hanging
            log.warning("%s", exc)
            return self._json(HTTPStatus.SERVICE_UNAVAILABLE,
                              {"error": "OptiBot is busy right now, please try again in a moment."})
        except Exception:
            log.exception("answer failed")
            return self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Something went wrong."})
        log.info("answered in %.1fs with %s (%d sources)", time.monotonic() - started,
                 result.model, len(result.sources))
        self._json(200, {"answer": result.text, "sources": result.sources[:3], "model": result.model})

    def log_message(self, fmt: str, *args) -> None:
        log.debug("%s " + fmt, self.address_string(), *args)


class Server(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR lets a second server bind the same port silently, and requests then
    # land on whichever process the OS picks (a stale one, after an edit). Fail loudly instead.
    allow_reuse_address = os.name != "nt"


def main() -> None:
    load_dotenv(ROOT.parent / ".env")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "httpx2", "google_genai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    port = int(os.getenv("PORT", "8000"))
    server = Server(("127.0.0.1", port), Handler)
    log.info("OptiBot mini running on http://localhost:%d", port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
