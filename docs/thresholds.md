# Why these alert thresholds

Alerts that fire on noise get ignored; alerts that never fire are useless. Each threshold below
is placed between **expected healthy behaviour** and **user-visible damage**.

The baselines in the table are design expectations for the demo app. They are not hand-waved:
`python scripts/baseline.py --window 10m` prints the **measured** baseline against the thresholds, and
the end-to-end test fails if healthy traffic exceeds a threshold, recording the measured table in
`artifacts/baseline.md` on every CI run.

| Alert | Condition | `for` | Expected healthy baseline | Rationale |
|---|---|---|---|---|
| ServiceDown | `up == 0` | 15s | up | A single failed scrape is not an outage; 3 consecutive failures at a 5s interval is. |
| HighErrorRate | 5xx ratio > 5% **and** > 0.2 req/s | 1m | about 0.2% (injected background noise) | 25x the baseline, so noise never trips it, yet well under the point where users notice. The traffic guard stops one failure out of three requests at 3am from paging. |
| HighLatencyP95 | p95 > 500ms **and** > 0.2 req/s | 1m | about 200-250ms (the slowest endpoint sits there by design) | 2x the healthy p95 and above the 250ms histogram bucket, so the quantile estimate is not interpolation noise. |
| TargetDown | `up == 0` for any non-app job | 1m | up | Observability components may restart briefly; sustained loss means blind spots. |
| HostHighCpu | idle CPU < 15% | 2m | low | Saturation signal; a long `for` avoids paging on short bursts. |

## Why the recording rules exist

`job:http_error_ratio:rate1m` and `job:http_request_duration_seconds:p95_1m` are computed once
and reused by the alerts, the dashboards and the report scripts, so **the dashboard shows the
exact number the alert evaluated**.

## Lab versus production timings

The lab uses a 5s scrape/evaluation interval and short `for:` windows so a full
fire-and-resolve cycle fits in a CI job. For production, use a 15-30s interval, `for: 5m` on
error/latency alerts, Alertmanager `group_wait: 30s`, `group_interval: 5m`, `repeat_interval: 4h`,
and prefer **multi-window burn-rate alerts** on an SLO over fixed thresholds.

## Histogram bucket choice

The latency histogram has buckets at 10, 25, 50, 100, 250, 500ms and 1, 2.5, 5s. A bucket edge
at 500ms means the alert threshold is evaluated exactly, not interpolated.
