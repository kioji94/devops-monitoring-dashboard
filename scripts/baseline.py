#!/usr/bin/env python3
"""Measure healthy-traffic baselines and compare them with the alert thresholds.

Thresholds should be justified by observed behaviour, not guessed. Run this while the
system is healthy and under normal load:

  python scripts/baseline.py --window 10m
"""

import argparse

import stacklib as s

ERROR_THRESHOLD = 0.05  # prometheus/rules/alerts.yml: HighErrorRate
LATENCY_THRESHOLD = 0.5  # prometheus/rules/alerts.yml: HighLatencyP95


def collect(window):
    app = s.APP_JOB
    ratio = f"job:http_error_ratio:rate1m{{{app}}}"
    p95 = f"job:http_request_duration_seconds:p95_1m{{{app}}}"
    return {
        "window": window,
        "rps": s.prom_scalar(f"avg_over_time(job:http_requests:rate1m{{{app}}}[{window}])"),
        "error_ratio_p99": s.prom_scalar(f"quantile_over_time(0.99, {ratio}[{window}])"),
        "p95_latency_p99": s.prom_scalar(f"quantile_over_time(0.99, {p95}[{window}])"),
        "p95_latency_avg": s.prom_scalar(f"avg_over_time({p95}[{window}])"),
    }


def headroom(threshold, observed):
    """How many times larger the threshold is than the observed baseline."""
    return float("inf") if not observed else threshold / observed


def render(data):
    lines = [
        f"# Baseline vs thresholds (window {data['window']})",
        "",
        "| Signal | Observed baseline | Threshold | Headroom |",
        "|---|---|---|---|",
    ]
    err, lat = data["error_ratio_p99"], data["p95_latency_p99"]
    if err is not None:
        lines.append(
            f"| 5xx ratio (p99 of 1m values) | {err * 100:.2f}% | {ERROR_THRESHOLD * 100:.0f}% | {headroom(ERROR_THRESHOLD, err):.1f}x |"
        )
    if lat is not None:
        lines.append(
            f"| p95 latency (p99 of 1m values) | {lat * 1000:.0f} ms | {LATENCY_THRESHOLD * 1000:.0f} ms | {headroom(LATENCY_THRESHOLD, lat):.1f}x |"
        )
    if data["rps"] is not None:
        lines.append(f"| Request rate (avg) | {data['rps']:.2f} req/s | - | - |")
    return "\n".join(lines) + "\n"


def generate(window):
    data = collect(window)
    return render(data), data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--window", default="10m")
    args = parser.parse_args()
    print(generate(args.window)[0])
