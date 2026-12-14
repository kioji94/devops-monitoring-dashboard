#!/usr/bin/env python3
"""Generate the Grafana dashboards (dashboards as code).

Usage: python scripts/build_dashboards.py
Writes grafana/dashboards/*.json. The JSON is committed; edit this file, not the JSON.
"""

import json
import pathlib

OUT = pathlib.Path(__file__).resolve().parent.parent / "grafana" / "dashboards"
PROM = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}
MIXED = {"type": "datasource", "uid": "-- Mixed --"}

APP = 'job="demo-app"'


class Dash:
    def __init__(self, uid, title, tags):
        self.uid, self.title, self.tags = uid, title, tags
        self.panels = []
        self._id = 0

    def _add(self, panel, pos):
        self._id += 1
        x, y, w, h = pos
        panel.update(id=self._id, gridPos={"x": x, "y": y, "w": w, "h": h})
        self.panels.append(panel)

    @staticmethod
    def _targets(targets, ds):
        out = []
        for i, t in enumerate(targets):
            expr, legend = t[0], t[1]
            target_ds = t[2] if len(t) > 2 else ds
            out.append(
                {
                    "refId": chr(65 + i),
                    "datasource": target_ds,
                    "expr": expr,
                    "legendFormat": legend,
                }
            )
        return out

    def stat(self, title, expr, pos, unit="short", steps=None, description=""):
        steps = steps or [{"color": "green", "value": None}]
        self._add(
            {
                "type": "stat",
                "title": title,
                "description": description,
                "datasource": PROM,
                "targets": [{"refId": "A", "datasource": PROM, "expr": expr, "instant": True}],
                "fieldConfig": {
                    "defaults": {
                        "unit": unit,
                        "thresholds": {"mode": "absolute", "steps": steps},
                        "noValue": "0",
                    },
                    "overrides": [],
                },
                "options": {
                    "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                    "colorMode": "background",
                    "graphMode": "area",
                },
            },
            pos,
        )

    def timeseries(self, title, targets, pos, unit="short", ds=PROM, description="", stack=False):
        custom = {"lineWidth": 2, "fillOpacity": 10}
        if stack:
            custom["stacking"] = {"mode": "normal", "group": "A"}
        self._add(
            {
                "type": "timeseries",
                "title": title,
                "description": description,
                "datasource": ds,
                "targets": self._targets(targets, ds),
                "fieldConfig": {"defaults": {"unit": unit, "custom": custom}, "overrides": []},
                "options": {
                    "legend": {"displayMode": "list", "placement": "bottom"},
                    "tooltip": {"mode": "multi"},
                },
            },
            pos,
        )

    def table(self, title, expr, pos):
        self._add(
            {
                "type": "table",
                "title": title,
                "datasource": PROM,
                "targets": [
                    {
                        "refId": "A",
                        "datasource": PROM,
                        "expr": expr,
                        "instant": True,
                        "format": "table",
                    }
                ],
                "transformations": [
                    {
                        "id": "organize",
                        "options": {
                            "excludeByName": {"Time": True, "__name__": True, "Value": True}
                        },
                    }
                ],
                "fieldConfig": {"defaults": {"noValue": "No alerts firing"}, "overrides": []},
            },
            pos,
        )

    def logs(self, title, expr, pos):
        self._add(
            {
                "type": "logs",
                "title": title,
                "datasource": LOKI,
                "targets": [{"refId": "A", "datasource": LOKI, "expr": expr, "queryType": "range"}],
                "options": {
                    "showTime": True,
                    "wrapLogMessage": True,
                    "sortOrder": "Descending",
                    "enableLogDetails": True,
                },
            },
            pos,
        )

    def build(self):
        return {
            "uid": self.uid,
            "title": self.title,
            "tags": self.tags,
            "timezone": "browser",
            "schemaVersion": 39,
            "version": 1,
            "editable": True,
            "refresh": "10s",
            "time": {"from": "now-15m", "to": "now"},
            "templating": {"list": []},
            "annotations": {
                "list": [
                    {
                        "name": "Alerts firing",
                        "datasource": PROM,
                        "enable": True,
                        "iconColor": "red",
                        "expr": 'ALERTS{alertstate="firing", severity=~"critical|warning"}',
                        "step": "15s",
                        "titleFormat": "{{alertname}}",
                        "textFormat": "{{severity}}: {{job}} {{instance}}",
                    }
                ]
            },
            "panels": self.panels,
        }

    def write(self, filename):
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / filename).write_text(json.dumps(self.build(), indent=2) + "\n", encoding="utf-8")


def service_overview():
    d = Dash("svc-overview", "Service Overview (RED + saturation)", ["monitoring-lab", "red"])
    red_green = [
        {"color": "red", "value": None},
        {"color": "yellow", "value": 0.99},
        {"color": "green", "value": 0.999},
    ]
    d.stat(
        "Availability (range)",
        f"avg_over_time(up{{{APP}}}[$__range])",
        (0, 0, 4, 4),
        "percentunit",
        red_green,
        "Share of scrapes where the service was up in the selected range.",
    )
    d.stat("Request rate", f"sum(job:http_requests:rate1m{{{APP}}})", (4, 0, 4, 4), "reqps")
    d.stat(
        "Error ratio (5xx)",
        f"job:http_error_ratio:rate1m{{{APP}}}",
        (8, 0, 4, 4),
        "percentunit",
        [
            {"color": "green", "value": None},
            {"color": "yellow", "value": 0.01},
            {"color": "red", "value": 0.05},
        ],
        "Alert threshold: 5% for 1m.",
    )
    d.stat(
        "p95 latency",
        f"job:http_request_duration_seconds:p95_1m{{{APP}}}",
        (12, 0, 4, 4),
        "s",
        [
            {"color": "green", "value": None},
            {"color": "yellow", "value": 0.3},
            {"color": "red", "value": 0.5},
        ],
        "Alert threshold: 500ms for 1m.",
    )
    d.stat(
        "Alerts firing",
        'count(ALERTS{alertstate="firing"}) or vector(0)',
        (16, 0, 4, 4),
        "short",
        [{"color": "green", "value": None}, {"color": "red", "value": 1}],
    )
    d.stat(
        "Injected error rate",
        f"app_chaos_error_rate{{{APP}}}",
        (20, 0, 4, 4),
        "percentunit",
        [{"color": "green", "value": None}, {"color": "orange", "value": 0.001}],
        "Fault injection currently active in the demo app (chaos endpoint).",
    )

    d.timeseries(
        "Traffic by endpoint",
        [(f"sum by (endpoint) (rate(http_requests_total{{{APP}}}[1m]))", "{{endpoint}}")],
        (0, 4, 12, 8),
        "reqps",
    )
    d.timeseries(
        "Errors: 5xx ratio",
        [(f"job:http_error_ratio:rate1m{{{APP}}}", "5xx ratio")],
        (12, 4, 12, 8),
        "percentunit",
    )
    d.timeseries(
        "Latency percentiles",
        [
            (
                f"histogram_quantile(0.50, sum by (le) (rate(http_request_duration_seconds_bucket{{{APP}}}[1m])))",
                "p50",
            ),
            (
                f"histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{{{APP}}}[1m])))",
                "p95",
            ),
            (
                f"histogram_quantile(0.99, sum by (le) (rate(http_request_duration_seconds_bucket{{{APP}}}[1m])))",
                "p99",
            ),
        ],
        (0, 12, 12, 8),
        "s",
    )
    d.timeseries(
        "Requests by status code",
        [(f"sum by (status) (rate(http_requests_total{{{APP}}}[1m]))", "{{status}}")],
        (12, 12, 12, 8),
        "reqps",
        stack=True,
    )
    d.timeseries(
        "Saturation: in-flight requests and CPU",
        [
            (f"http_requests_in_progress{{{APP}}}", "in-flight requests"),
            (f"rate(process_cpu_seconds_total{{{APP}}}[1m])", "app CPU cores"),
        ],
        (0, 20, 12, 8),
    )
    d.timeseries(
        "Business: orders by outcome",
        [(f"sum by (outcome) (rate(app_orders_total{{{APP}}}[1m]))", "{{outcome}}")],
        (12, 20, 12, 8),
        "ops",
    )
    return d


def infrastructure():
    d = Dash("infra", "Infrastructure (host + containers)", ["monitoring-lab", "infra"])
    d.timeseries(
        "Host CPU usage",
        [('1 - avg(rate(node_cpu_seconds_total{mode="idle"}[1m]))', "cpu used")],
        (0, 0, 8, 8),
        "percentunit",
    )
    d.timeseries(
        "Host memory used",
        [("1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes", "memory used")],
        (8, 0, 8, 8),
        "percentunit",
    )
    d.timeseries(
        "Root filesystem used",
        [
            (
                'max(1 - node_filesystem_avail_bytes{mountpoint="/"} / node_filesystem_size_bytes{mountpoint="/"})',
                "disk used",
            )
        ],
        (16, 0, 8, 8),
        "percentunit",
    )
    d.timeseries(
        "Load average",
        [("node_load1", "1m"), ("node_load5", "5m"), ("node_load15", "15m")],
        (0, 8, 8, 8),
    )
    d.timeseries(
        "Network throughput",
        [
            (
                'sum(rate(node_network_receive_bytes_total{device!~"lo|veth.*|br-.*|docker.*"}[1m]))',
                "receive",
            ),
            (
                'sum(rate(node_network_transmit_bytes_total{device!~"lo|veth.*|br-.*|docker.*"}[1m]))',
                "transmit",
            ),
        ],
        (8, 8, 8, 8),
        "Bps",
    )
    d.timeseries("Scrape targets up", [("up", "{{job}}")], (16, 8, 8, 8))
    d.timeseries(
        "Container CPU",
        [('sum by (name) (rate(container_cpu_usage_seconds_total{name!=""}[1m]))', "{{name}}")],
        (0, 16, 12, 8),
        "short",
    )
    d.timeseries(
        "Container memory (working set)",
        [('container_memory_working_set_bytes{name!=""}', "{{name}}")],
        (12, 16, 12, 8),
        "bytes",
    )
    return d


def alerts_and_logs():
    d = Dash("alerts-logs", "Alerts, Incidents and Logs", ["monitoring-lab", "alerting", "logs"])
    d.table("Currently firing alerts", 'ALERTS{alertstate="firing"}', (0, 0, 12, 8))
    d.timeseries(
        "Alert history (pending + firing)",
        [
            (
                'count by (alertname, alertstate) (ALERTS{alertstate=~"pending|firing"})',
                "{{alertname}} {{alertstate}}",
            )
        ],
        (12, 0, 12, 8),
    )
    d.timeseries(
        "5xx rate (metrics) vs error log rate (logs)",
        [
            (
                f'sum(rate(http_requests_total{{{APP},status=~"5.."}}[1m]))',
                "5xx/s from metrics",
                PROM,
            ),
            (
                'sum(rate({service="demo-app"} | json | status >= 500 [1m]))',
                "5xx/s from logs",
                LOKI,
            ),
        ],
        (0, 8, 24, 8),
        "ops",
        ds=MIXED,
        description="A metric spike and the log lines behind it should line up.",
    )
    d.logs(
        "demo-app error logs (5xx)", '{service="demo-app"} | json | status >= 500', (0, 16, 24, 9)
    )
    d.logs("demo-app all logs", '{service="demo-app"} | json', (0, 25, 24, 9))
    return d


if __name__ == "__main__":
    service_overview().write("service-overview.json")
    infrastructure().write("infrastructure.json")
    alerts_and_logs().write("alerts-and-logs.json")
    print(f"wrote dashboards to {OUT}")
