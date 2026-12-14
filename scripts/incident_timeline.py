#!/usr/bin/env python3
"""Reconstruct an incident timeline from stored metrics (the ALERTS series in Prometheus).

python scripts/incident_timeline.py --window 6h --out artifacts/timeline.md
"""

import argparse
import time
from datetime import UTC, datetime

import stacklib as s
from availability_report import window_seconds

STEP = 15


def intervals_from_points(timestamps, step):
    """Group sorted timestamps into (start, end) runs; a gap over 2*step starts a new run."""
    runs = []
    for ts in sorted(timestamps):
        if runs and ts - runs[-1][1] <= 2 * step:
            runs[-1][1] = ts
        else:
            runs.append([ts, ts])
    return [(start, end) for start, end in runs]


def peak_between(series_values, start, end):
    values = [float(v) for ts, v in series_values if start <= ts <= end and v != "NaN"]
    return max(values) if values else None


def build(window):
    end = int(time.time())
    start = end - window_seconds(window)
    firing = s.prom_range('ALERTS{alertstate="firing"}', start, end, STEP)
    ratio = s.prom_range(f"job:http_error_ratio:rate1m{{{s.APP_JOB}}}", start, end, STEP)
    p95 = s.prom_range(f"job:http_request_duration_seconds:p95_1m{{{s.APP_JOB}}}", start, end, STEP)
    ratio_values = ratio[0]["values"] if ratio else []
    p95_values = p95[0]["values"] if p95 else []

    incidents = []
    for series in firing:
        labels = series["metric"]
        stamps = [ts for ts, _ in series["values"]]
        for first, last in intervals_from_points(stamps, STEP):
            incidents.append(
                {
                    "alertname": labels.get("alertname"),
                    "severity": labels.get("severity"),
                    "target": labels.get("instance") or labels.get("job", ""),
                    "start": first,
                    "end": last,
                    "duration_s": last - first + STEP,
                    "peak_error_ratio": peak_between(ratio_values, first, last),
                    "peak_p95_s": peak_between(p95_values, first, last),
                }
            )
    return sorted(incidents, key=lambda i: i["start"])


def fmt_ts(ts):
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%H:%M:%S")


def render(incidents, window):
    lines = [f"# Incident timeline: last {window} (UTC)", ""]
    if not incidents:
        return "\n".join(lines + ["No alerts fired in this period."]) + "\n"
    lines += [
        "| Start | End | Duration | Alert | Severity | Target | Peak 5xx ratio | Peak p95 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for i in incidents:
        err = "-" if i["peak_error_ratio"] is None else f"{i['peak_error_ratio'] * 100:.1f}%"
        lat = "-" if i["peak_p95_s"] is None else f"{i['peak_p95_s'] * 1000:.0f} ms"
        lines.append(
            f"| {fmt_ts(i['start'])} | {fmt_ts(i['end'])} | {i['duration_s']}s | {i['alertname']} "
            f"| {i['severity']} | {i['target']} | {err} | {lat} |"
        )
    return "\n".join(lines) + "\n"


def generate(window):
    incidents = build(window)
    return render(incidents, window), incidents


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--window", default="6h")
    parser.add_argument("--out")
    args = parser.parse_args()
    text, _ = generate(args.window)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
