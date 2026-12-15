#!/usr/bin/env python3
"""Availability report for a chosen period, computed from stored Prometheus metrics.

python scripts/availability_report.py --window 24h --slo 0.995 --out artifacts/availability.md
"""

import argparse
import re

import stacklib as s

UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def window_seconds(window):
    match = re.fullmatch(r"(\d+)([smhdw])", window)
    if not match:
        raise ValueError(f"bad window {window!r}; use e.g. 30m, 24h, 7d")
    return int(match.group(1)) * UNITS[match.group(2)]


def budget_consumed(success_ratio, slo):
    """Fraction of the error budget used (1.0 = budget exhausted)."""
    budget = 1 - slo
    return (1 - success_ratio) / budget if budget > 0 else float("inf")


def collect(window):
    app = s.APP_JOB
    return {
        "window": window,
        "scrape_availability": s.prom_scalar(f"avg_over_time(up{{{app}}}[{window}])"),
        "errors": s.prom_scalar(
            f'sum(increase(http_requests_total{{{app},status=~"5.."}}[{window}]))', 0.0
        ),
        "requests": s.prom_scalar(f"sum(increase(http_requests_total{{{app}}}[{window}]))", 0.0),
        "p95_max": s.prom_scalar(
            f"max_over_time(job:http_request_duration_seconds:p95_1m{{{app}}}[{window}])"
        ),
        # The p95 series is NaN while there is no traffic (e.g. during an outage) and a plain
        # avg_over_time would turn the whole average into NaN. `m == m` drops the NaN samples.
        "p95_avg": s.prom_scalar(
            f"avg_over_time((job:http_request_duration_seconds:p95_1m{{{app}}} == job:http_request_duration_seconds:p95_1m{{{app}}})[{window}:15s])"
        ),
        "peak_error_ratio": s.prom_scalar(
            f"max_over_time(job:http_error_ratio:rate1m{{{app}}}[{window}])"
        ),
    }


def render(data, slo):
    window = data["window"]
    seconds = window_seconds(window)
    avail = data["scrape_availability"]
    lines = [f"# Availability report: last {window}", ""]
    if avail is None:
        return "\n".join(lines + ["No data for the period."]) + "\n"
    downtime = (1 - avail) * seconds
    lines += [
        "| Metric | Value |",
        "|---|---|",
        f"| Service availability (scrape-based) | {avail * 100:.3f}% |",
        f"| Estimated downtime | {downtime:.0f}s ({downtime / 60:.1f} min) |",
        f"| Requests served | {data['requests']:.0f} |",
        f"| 5xx responses | {data['errors']:.0f} |",
    ]
    if data["requests"]:
        ratio = 1 - data["errors"] / data["requests"]
        used = budget_consumed(ratio, slo)
        lines += [
            f"| Request success ratio | {ratio * 100:.3f}% |",
            f"| SLO target | {slo * 100:.2f}% -> **{'MET' if ratio >= slo and avail >= slo else 'MISSED'}** |",
            f"| Error budget consumed | {used * 100:.0f}% |",
        ]
    if data["p95_max"] is not None:

        def ms(value):
            return "n/a" if value is None else f"{value * 1000:.0f} ms"

        lines.append(
            f"| p95 latency (avg / worst minute) | {ms(data['p95_avg'])} / {ms(data['p95_max'])} |"
        )
    if data["peak_error_ratio"] is not None:
        lines.append(f"| Peak 1m error ratio | {data['peak_error_ratio'] * 100:.1f}% |")
    return "\n".join(lines) + "\n"


def generate(window, slo=0.995):
    data = collect(window)
    return render(data, slo), data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--window", default="24h")
    parser.add_argument("--slo", type=float, default=0.995)
    parser.add_argument("--out")
    args = parser.parse_args()
    text, _ = generate(args.window, args.slo)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
