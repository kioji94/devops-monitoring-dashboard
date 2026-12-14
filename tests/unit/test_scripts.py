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
