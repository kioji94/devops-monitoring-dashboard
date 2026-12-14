"""Demo service instrumented for Prometheus.

Exposes RED metrics (rate, errors, duration), a business metric, saturation gauges and
fault-injection ("chaos") controls so incidents can be simulated on demand.
"""

import json
import logging
import os
import random
import sys
import threading
import time

from flask import Flask, Response, g, jsonify, request
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
    platform_collector,
    process_collector,
)

VERSION = os.getenv("APP_VERSION", "1.0.0")
BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)
UNINSTRUMENTED = ("/metrics", "/healthz", "/chaos")
# (path, min_s, max_s): simulated work per endpoint
WORK = {
    "/api/orders": (0.010, 0.080),
    "/api/checkout": (0.030, 0.150),
    "/api/report": (0.150, 0.250),
}


class Chaos:
    """Thread-safe fault-injection state."""

    def __init__(self, baseline_error_rate=0.0):
        self._lock = threading.Lock()
        self.baseline_error_rate = baseline_error_rate
        self.error_rate = 0.0
        self.latency_ms = 0

    def snapshot(self):
        with self._lock:
            return {
                "error_rate": self.error_rate,
                "latency_ms": self.latency_ms,
                "baseline_error_rate": self.baseline_error_rate,
            }

    def set(self, error_rate, latency_ms):
        with self._lock:
            self.error_rate = error_rate
            self.latency_ms = latency_ms

    def effective_error_rate(self):
        with self._lock:
            return min(1.0, self.baseline_error_rate + self.error_rate)


def _json_logger():
    logger = logging.getLogger("demo-app")
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def create_app(seed=None, sleep_fn=time.sleep, baseline_error_rate=None):
    """Application factory. Each app gets its own metrics registry (test isolation)."""
    app = Flask(__name__)
    rng = random.Random(seed)
    log = _json_logger()
    if baseline_error_rate is None:
        baseline_error_rate = float(os.getenv("BASELINE_ERROR_RATE", "0"))
    chaos = Chaos(baseline_error_rate)

    registry = CollectorRegistry()
    process_collector.ProcessCollector(registry=registry)
    platform_collector.PlatformCollector(registry=registry)
    requests_total = Counter(
        "http_requests_total",
        "HTTP requests handled, by method, route and status code.",
        ["method", "endpoint", "status"],
        registry=registry,
    )
    duration = Histogram(
        "http_request_duration_seconds",
        "HTTP request latency in seconds.",
        ["method", "endpoint"],
        buckets=BUCKETS,
        registry=registry,
    )
    in_progress = Gauge(
        "http_requests_in_progress", "Requests currently being served.", registry=registry
    )
    orders = Counter(
        "app_orders_total", "Orders processed, by business outcome.", ["outcome"], registry=registry
    )
    chaos_error = Gauge(
        "app_chaos_error_rate", "Injected extra error probability (0-1).", registry=registry
    )
    chaos_latency = Gauge(
        "app_chaos_latency_ms", "Injected extra latency in milliseconds.", registry=registry
    )
    build_info = Gauge("app_build_info", "Build information.", ["version"], registry=registry)
    build_info.labels(VERSION).set(1)

    # Pre-create series so rates/ratios exist (at 0) before the first error happens.
    for path in WORK:
        for status in ("200", "500"):
            requests_total.labels("GET", path, status)
        duration.labels("GET", path)
    orders.labels("created")
    orders.labels("rejected")

    app.config["REGISTRY"] = registry
    app.config["CHAOS"] = chaos

    def instrumented():
        return request.path not in UNINSTRUMENTED

    @app.before_request
    def start():
        g.start = time.perf_counter()
        if instrumented():
            in_progress.inc()
            g.counted = True
        if request.path.startswith("/api/"):
            snap = chaos.snapshot()
            if snap["latency_ms"]:
                sleep_fn(snap["latency_ms"] / 1000.0)
            if rng.random() < chaos.effective_error_rate():
                return jsonify(error="injected failure"), 500
        return None

    @app.after_request
    def record(response):
        if instrumented():
            endpoint = request.url_rule.rule if request.url_rule else "unmatched"
            elapsed = time.perf_counter() - g.start
            requests_total.labels(request.method, endpoint, str(response.status_code)).inc()
            duration.labels(request.method, endpoint).observe(elapsed)
            status = response.status_code
            log.info(
                json.dumps(
                    {
                        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                        "level": "error" if status >= 500 else "warn" if status >= 400 else "info",
                        "msg": "request",
                        "method": request.method,
                        "path": request.path,
                        "endpoint": endpoint,
                        "status": status,
                        "duration_ms": round(elapsed * 1000, 1),
                    }
                )
            )
        return response

    @app.teardown_request
    def finish(_exc):
        if g.get("counted"):
            in_progress.dec()

    def work(path):
        low, high = WORK[path]
        sleep_fn(rng.uniform(low, high))

    @app.get("/")
    def index():
        return jsonify(service="demo-app", version=VERSION)

    @app.get("/api/orders")
    def list_orders():
        work("/api/orders")
        outcome = "created" if rng.random() < 0.9 else "rejected"
        orders.labels(outcome).inc()
        return jsonify(order=outcome)

    @app.get("/api/checkout")
    def checkout():
        work("/api/checkout")
        orders.labels("created").inc()
        return jsonify(status="paid")

    @app.get("/api/report")
    def report():
        work("/api/report")
        return jsonify(rows=rng.randint(100, 500))

    @app.get("/healthz")
    def healthz():
        return jsonify(status="ok")

    @app.get("/metrics")
    def metrics():
        return Response(generate_latest(registry), mimetype=CONTENT_TYPE_LATEST)

    @app.get("/chaos")
    def chaos_state():
        return jsonify(chaos.snapshot())

    @app.post("/chaos")
    def chaos_set():
        body = request.get_json(silent=True) or {}
        try:
            error_rate = float(body.get("error_rate", 0))
            latency_ms = int(body.get("latency_ms", 0))
        except (TypeError, ValueError):
            return jsonify(error="error_rate must be a number, latency_ms an integer"), 400
        if not 0 <= error_rate <= 1 or not 0 <= latency_ms <= 10000:
            return jsonify(error="error_rate must be in [0,1], latency_ms in [0,10000]"), 400
        chaos.set(error_rate, latency_ms)
        chaos_error.set(error_rate)
        chaos_latency.set(latency_ms)
        return jsonify(chaos.snapshot())

    @app.delete("/chaos")
    def chaos_reset():
        chaos.set(0.0, 0)
        chaos_error.set(0)
        chaos_latency.set(0)
        return jsonify(chaos.snapshot())

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000)
