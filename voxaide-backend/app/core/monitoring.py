"""Single-worker HTTP metrics and bounded sliding-window limits."""
from collections import Counter, OrderedDict, deque
import hmac
import os
import secrets
from threading import Lock
from time import monotonic

from flask import Response, current_app, g, jsonify, request

from app.core.logging import logger


class Limits:
    def __init__(self, capacity=4096):
        self.capacity = capacity
        self.lock = Lock()
        self.windows = OrderedDict()

    def allow(self, key, maximum):
        with self.lock:
            now = monotonic()
            while self.windows and next(iter(self.windows.values()))[-1] <= now - 60:
                self.windows.popitem(last=False)
            if key not in self.windows and len(self.windows) >= self.capacity:
                return False
            window = self.windows.setdefault(key, deque())
            while window and window[0] <= now - 60:
                window.popleft()
            if len(window) >= maximum:
                return False
            window.append(now)
            self.windows.move_to_end(key)
            return True


def limited(scope, maximum):
    # Never use caller-supplied forwarding headers or unverified identities.
    identity = g.user["uid"] if scope in ("chat", "preview") else request.remote_addr
    if not current_app.extensions["limits"].allow((scope, identity), maximum):
        return jsonify(error="Too many requests. Retry shortly."), 429, {"Retry-After": "60"}


def install(app):
    app.extensions["limits"] = Limits()
    counts, durations, slow = Counter(), Counter(), Counter()
    lock = Lock()
    token = os.getenv("METRICS_TOKEN", "")
    if token and (len(token) < 32 or not token.isascii() or not token.isprintable()
                  or any(c.isspace() for c in token) or token in (
                      os.getenv("AUDIO_LINK_SECRET"), os.getenv("WIDGET_SESSION_SECRET"), os.getenv("GEMINI_API_KEY"))):
        raise RuntimeError("Set an independent METRICS_TOKEN with at least 32 printable ASCII characters")

    @app.before_request
    def begin():
        g.started = monotonic()
        g.request_id = secrets.token_hex(16)

    @app.after_request
    def finish(response):
        if not hasattr(g, "started"):
            return response
        response.headers["X-Request-ID"] = g.request_id
        endpoint = request.endpoint or "unmatched"
        if endpoint == "metrics":
            response.headers["Cache-Control"] = "no-store"
            return response
        elapsed = monotonic() - g.started
        status = response.status_code
        with lock:
            counts[endpoint, status] += 1
            durations[endpoint] += elapsed
            slow[endpoint] += int(elapsed >= 5)
        if status >= 500 or elapsed >= 5:
            logger.warning("HTTP request alert", endpoint=endpoint, status=status,
                           request_id=g.request_id, duration_ms=round(elapsed * 1000))
        return response

    @app.get("/metrics")
    def metrics():
        if not token or not hmac.compare_digest(request.headers.get("Authorization", "").encode(),
                                                ("Bearer " + token).encode()):
            return "", 404
        with lock:
            lines = ["# TYPE voxaide_http_requests_total counter"]
            for (endpoint, status), number in sorted(counts.items()):
                lines.append(f'voxaide_http_requests_total{{endpoint="{endpoint}",status="{status}"}} {number}')
            for name, values in (("duration_seconds_total", durations), ("slow_requests_total", slow)):
                lines.append(f"# TYPE voxaide_http_{name} counter")
                for endpoint, value in sorted(values.items()):
                    lines.append(f'voxaide_http_{name}{{endpoint="{endpoint}"}} {value}')
        return Response("\n".join(lines) + "\n", content_type="text/plain; version=0.0.4; charset=utf-8")
