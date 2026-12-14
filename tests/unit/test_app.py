import pytest
from main import WORK, create_app


@pytest.fixture
def slept():
    return []


@pytest.fixture
def app(slept):
    return create_app(seed=1, sleep_fn=slept.append, baseline_error_rate=0.0)


@pytest.fixture
def client(app):
    return app.test_client()


def sample(app, name, labels=None):
    return app.config["REGISTRY"].get_sample_value(name, labels or {})


def test_index_and_health(client):
    assert client.get("/").get_json()["service"] == "demo-app"
    assert client.get("/healthz").get_json() == {"status": "ok"}


def test_request_counter_and_histogram_recorded(app, client):
    for _ in range(3):
        assert client.get("/api/orders").status_code == 200
    labels = {"method": "GET", "endpoint": "/api/orders", "status": "200"}
    assert sample(app, "http_requests_total", labels) == 3
    count = sample(
        app, "http_request_duration_seconds_count", {"method": "GET", "endpoint": "/api/orders"}
    )
    assert count == 3


def test_series_preinitialised_so_error_ratio_exists_before_first_error(app):
    for path in WORK:
        labels = {"method": "GET", "endpoint": path, "status": "500"}
        assert sample(app, "http_requests_total", labels) == 0


def test_business_metric_increments(app, client):
    client.get("/api/checkout")
    assert sample(app, "app_orders_total", {"outcome": "created"}) >= 1


def test_unknown_route_uses_bounded_label(app, client):
    assert client.get("/does/not/exist/123").status_code == 404
    labels = {"method": "GET", "endpoint": "unmatched", "status": "404"}
    assert sample(app, "http_requests_total", labels) == 1


def test_metrics_endpoint_is_not_self_instrumented(app, client):
    client.get("/metrics")
    client.get("/healthz")
    body = client.get("/metrics").get_data(as_text=True)
    assert 'endpoint="/metrics"' not in body
    assert 'endpoint="/healthz"' not in body
    assert "http_request_duration_seconds_bucket" in body
    assert "process_cpu_seconds_total" in body


def test_chaos_errors_are_injected_and_counted(app, client):
    assert client.post("/chaos", json={"error_rate": 1.0}).status_code == 200
    assert client.get("/api/orders").status_code == 500
    labels = {"method": "GET", "endpoint": "/api/orders", "status": "500"}
    assert sample(app, "http_requests_total", labels) == 1
    assert sample(app, "app_chaos_error_rate") == 1.0


def test_chaos_does_not_affect_health_or_metrics(client):
    client.post("/chaos", json={"error_rate": 1.0, "latency_ms": 500})
    assert client.get("/healthz").status_code == 200
    assert client.get("/metrics").status_code == 200


def test_chaos_latency_is_applied_to_api_routes(client, slept):
    client.post("/chaos", json={"latency_ms": 800})
    client.get("/api/orders")
    assert 0.8 in slept


def test_chaos_reset(app, client):
    client.post("/chaos", json={"error_rate": 1.0, "latency_ms": 100})
    body = client.delete("/chaos").get_json()
    assert body["error_rate"] == 0 and body["latency_ms"] == 0
    assert client.get("/api/orders").status_code == 200
    assert sample(app, "app_chaos_latency_ms") == 0


@pytest.mark.parametrize(
    "payload",
    [{"error_rate": 2}, {"error_rate": -0.1}, {"latency_ms": 999999}, {"error_rate": "abc"}],
)
def test_chaos_rejects_invalid_input(client, payload):
    assert client.post("/chaos", json=payload).status_code == 400


def test_baseline_error_rate_applies():
    app = create_app(seed=2, sleep_fn=lambda _s: None, baseline_error_rate=1.0)
    assert app.test_client().get("/api/orders").status_code == 500


def test_in_progress_gauge_returns_to_zero(app, client):
    client.get("/api/orders")
    client.post("/chaos", json={"error_rate": 1.0})
    client.get("/api/orders")
    assert sample(app, "http_requests_in_progress") == 0
