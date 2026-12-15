import pytest
import stacklib
from availability_report import budget_consumed, render, window_seconds
from baseline import headroom
from incident_timeline import intervals_from_points, peak_between


def test_window_seconds():
    assert window_seconds("90s") == 90
    assert window_seconds("30m") == 1800
    assert window_seconds("24h") == 86400
    assert window_seconds("7d") == 604800
    with pytest.raises(ValueError):
        window_seconds("soon")


def test_budget_consumed():
    assert budget_consumed(0.995, 0.995) == pytest.approx(1.0)  # exactly on SLO = budget spent
    assert budget_consumed(0.99, 0.995) == pytest.approx(2.0)
    assert budget_consumed(1.0, 0.995) == 0


def test_render_reports_slo_missed():
    data = {
        "window": "1h",
        "scrape_availability": 0.98,
        "errors": 100.0,
        "requests": 1000.0,
        "p95_max": 1.0,
        "p95_avg": 0.2,
        "peak_error_ratio": 0.4,
    }
    text = render(data, 0.995)
    assert "MISSED" in text
    assert "98.000%" in text
    assert "Estimated downtime" in text


def test_render_handles_no_data():
    assert "No data" in render({"window": "1h", "scrape_availability": None}, 0.995)


def test_render_survives_missing_p95_average():
    """Regression (seen in CI): p95 is NaN during an outage, so the average was None while the
    worst-minute value existed, and formatting None * 1000 raised TypeError."""
    data = {
        "window": "10m",
        "scrape_availability": 0.9,
        "errors": 50.0,
        "requests": 500.0,
        "p95_max": 0.9,
        "p95_avg": None,
        "peak_error_ratio": 0.4,
    }
    text = render(data, 0.995)
    assert "n/a / 900 ms" in text


def test_p95_average_query_drops_nan_samples(monkeypatch):
    """The average must be taken over non-NaN samples (`m == m` filter in a subquery)."""
    import availability_report

    queries = []
    monkeypatch.setattr(
        availability_report.s, "prom_scalar", lambda expr, default=None: queries.append(expr) or 1.0
    )
    availability_report.collect("300s")
    avg_query = next(q for q in queries if q.startswith("avg_over_time((job:http_request_duration"))
    assert " == " in avg_query and "[300s:15s]" in avg_query


def test_intervals_split_on_gaps():
    stamps = [0, 15, 30, 45, 200, 215]
    assert intervals_from_points(stamps, 15) == [(0, 45), (200, 215)]


def test_intervals_single_point_and_empty():
    assert intervals_from_points([100], 15) == [(100, 100)]
    assert intervals_from_points([], 15) == []


def test_peak_between_ignores_outside_and_nan():
    values = [[0, "0.1"], [15, "0.5"], [30, "NaN"], [45, "0.9"]]
    assert peak_between(values, 10, 40) == 0.5
    assert peak_between(values, 100, 200) is None


def test_headroom():
    assert headroom(0.05, 0.01) == pytest.approx(5)
    assert headroom(0.05, 0) == float("inf")


def test_wait_until_returns_value_and_times_out():
    calls = iter([None, None, "ready"])
    assert stacklib.wait_until(lambda: next(calls), timeout=5, interval=0.01) == "ready"
    with pytest.raises(TimeoutError):
        stacklib.wait_until(lambda: False, timeout=0.05, interval=0.01, desc="never")
