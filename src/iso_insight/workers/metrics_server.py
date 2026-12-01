"""Embedded HTTP server exposing one worker's metrics (pull model).

A tiny stdlib :class:`ThreadingHTTPServer` — no extra dependency, no new
process: the Celery worker serves ``GET /metrics`` itself so Prometheus
can scrape it. Started once per prefork child on ``worker_process_init``;
when the port is unavailable (e.g. a sibling child holds it) the server
is skipped and logged — one server per host is enough (compose runs a
single worker process).
"""

from __future__ import annotations

import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from iso_insight.ports.metrics import Metrics

logger = logging.getLogger("iso_insight.metrics")


class MetricsHttpServer:
    """Serves ``GET /metrics`` from a :class:`Metrics` port (daemon thread)."""

    def __init__(self, metrics: Metrics, *, host: str = "0.0.0.0", port: int = 9100) -> None:
        self._metrics = metrics
        self._host = host
        self._port = port
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def bound_port(self) -> int | None:
        """The port actually bound (differs for ephemeral binds); None when stopped."""
        return self._httpd.server_address[1] if self._httpd is not None else None

    def start(self) -> bool:
        """Bind and serve in a daemon thread.

        ``port <= 0`` disables the server; an unavailable port is logged
        and skipped — metrics must never take the worker down.
        """
        if self._port <= 0 or self._httpd is not None:
            return False
        metrics = self._metrics

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path in ("/metrics", "/"):
                    body = metrics.render()
                    self.send_response(200)
                    self.send_header("Content-Type", metrics.content_type)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def log_message(self, *args: object) -> None:
                pass  # per-request logging would drown the worker logs

        try:
            self._httpd = ThreadingHTTPServer((self._host, self._port), _Handler)
        except OSError:
            logger.warning("Port %s unavailable — skipping the embedded metrics server", self._port)
            return False
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        """Stop serving (idempotent — safe at both worker shutdown signals)."""
        httpd = self._httpd
        if httpd is None:
            return
        httpd.shutdown()
        httpd.server_close()
        self._httpd = None
        self._thread = None
