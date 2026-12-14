#!/usr/bin/env python3
"""End-to-end test of the whole monitoring stack against a running `docker compose up`.

It proves the tool does what it is built for:
  1. every component is ready and Prometheus scrapes every target
  2. custom application metrics (rate / errors / latency / business) are collected
  3. Grafana has the datasources + provisioned dashboards and can query Prometheus and Loki
  4. container logs reach Loki through Alloy
  5. healthy baseline stays below the alert thresholds and no alert fires
  6. a simulated incident (errors + latency) makes alerts FIRE in Prometheus, reach
     Alertmanager, and are written to the incident history by the webhook receiver
  7. the same alerts RESOLVE after recovery
  8. a service outage fires ServiceDown and resolves after restart (E2E_OUTAGE=0 to skip)
  9. the availability report and incident timeline are reconstructed from stored metrics

Exit code is non-zero if any check fails. Artifacts are written to $ARTIFACT_DIR (artifacts/).
"""

import json
import os
import pathlib
import subprocess
import sys
import threading
import time
import urllib.parse

import availability_report
import baseline
import incident_timeline
import loadgen
import stacklib as s

REPO = pathlib.Path(__file__).resolve().parent.parent
ARTIFACTS = pathlib.Path(os.getenv("ARTIFACT_DIR", REPO / "artifacts"))
FIRE_TIMEOUT = int(os.getenv("E2E_FIRE_TIMEOUT", "240"))
RESOLVE_TIMEOUT = int(os.getenv("E2E_RESOLVE_TIMEOUT", "240"))
RUN_OUTAGE = os.getenv("E2E_OUTAGE", "1") != "0"
REQUIRE_CADVISOR = os.getenv("E2E_REQUIRE_CADVISOR", "0") == "1"
REQUIRED_JOBS = {
    "prometheus",
    "demo-app",
    "node-exporter",
    "alertmanager",
    "incident-recorder",
    "loki",
    "grafana",
}
DASHBOARDS = {
    "Service Overview (RED + saturation)",
    "Infrastructure (host + containers)",
    "Alerts, Incidents and Logs",
}
INCIDENT_ALERTS = {"HighErrorRate", "HighLatencyP95"}


class Report:
    def __init__(self):
        self.rows = []

    def run(self, name, fn):
        started = time.time()
        try:
            detail, ok = fn() or "", True
        except Exception as exc:  # noqa: BLE001 - every failure is reported, not raised
            detail, ok = f"{type(exc).__name__}: {exc}", False
        seconds = round(time.time() - started, 1)
        self.rows.append({"name": name, "ok": ok, "detail": str(detail), "seconds": seconds})
        print(f"[{'PASS' if ok else 'FAIL'}] {name} ({seconds}s) {detail}", flush=True)
        return ok

    @property
    def failed(self):
        return [r for r in self.rows if not r["ok"]]

    def markdown(self):
        lines = [
            "# End-to-end test results",
            "",
            "| Result | Check | Time | Detail |",
            "|---|---|---|---|",
        ]
        for r in self.rows:
            detail = r["detail"].replace("|", "/").replace("\n", " ")[:200]
            lines.append(
                f"| {'PASS' if r['ok'] else 'FAIL'} | {r['name']} | {r['seconds']}s | {detail} |"
            )
        return "\n".join(lines) + "\n"


# ---- small probes -------------------------------------------------------------------------
def ok_200(url, auth=None):
    return lambda: s.http("GET", url, auth=auth)[0] == 200


def alertmanager_active():
    data = s.get_json(
        f"{s.URLS['alertmanager']}/api/v2/alerts?active=true&silenced=false&inhibited=false"
    )
    return {a["labels"]["alertname"] for a in data}


def recorder_events():
    return s.get_json(f"{s.URLS['recorder']}/incidents")


def recorder_has(status, names):
    seen = {e["alertname"] for e in recorder_events() if e["status"] == status}
    return names <= seen


def loki_lines(query, minutes=10):
    now = time.time_ns()
    params = {"query": query, "limit": 20, "start": now - minutes * 60 * 10**9, "end": now}
    data = s.get_json(f"{s.URLS['loki']}/loki/api/v1/query_range?{urllib.parse.urlencode(params)}")
    return [v for stream in data["data"]["result"] for v in stream["values"]]


def compose(*args):
    subprocess.run(
        ["docker", "compose", *args], cwd=REPO, check=True, capture_output=True, text=True
    )


def no_alert_states(names):
    states = s.prom_alerts()
    return not any(name in states for name in names)


# ---- phases -------------------------------------------------------------------------------
def phase_stack_ready(report):
    probes = {
        "demo-app": ok_200(f"{s.URLS['app']}/healthz"),
        "prometheus": ok_200(f"{s.URLS['prometheus']}/-/ready"),
        "alertmanager": ok_200(f"{s.URLS['alertmanager']}/-/ready"),
        "grafana": ok_200(f"{s.URLS['grafana']}/api/health"),
        "loki": ok_200(f"{s.URLS['loki']}/ready"),
        "incident-recorder": ok_200(f"{s.URLS['recorder']}/healthz"),
    }
    for name, probe in probes.items():
        report.run(
            f"{name} is ready",
            lambda p=probe, n=name: s.wait_until(p, 180, desc=f"{n} ready") and "ready",
        )
    if report.failed:
        return False

    def targets_up():
        up = {r["metric"]["job"]: r["value"][1] == "1" for r in s.prom_query("up")}
        missing = sorted(j for j in REQUIRED_JOBS if not up.get(j))
        return not missing

    def explain():
        s.wait_until(targets_up, 120, desc="all scrape targets up")
        up = {r["metric"]["job"]: r["value"][1] for r in s.prom_query("up")}
        note = "" if up.get("cadvisor") == "1" else " (cadvisor not up: container panels empty)"
        if REQUIRE_CADVISOR and up.get("cadvisor") != "1":
            raise AssertionError("cadvisor target is down")
        return f"{len(up)} targets scraped{note}"

    return report.run("Prometheus scrapes every target", explain)


def phase_metrics_and_grafana(report):
    app = s.APP_JOB

    def custom_metrics():
        def have():
            return (
                (s.prom_scalar(f"sum(rate(http_requests_total{{{app}}}[1m]))", 0) or 0) > 0
                and (s.prom_scalar(f"count(http_request_duration_seconds_bucket{{{app}}})", 0) or 0)
                > 0
                and (s.prom_scalar(f"sum(app_orders_total{{{app}}})", 0) or 0) > 0
                and (s.prom_scalar(f"count(process_cpu_seconds_total{{{app}}})", 0) or 0) > 0
            )

        s.wait_until(have, 90, desc="custom app metrics in Prometheus")
        return "request rate, latency histogram, orders and process metrics present"

    def recording_rules():
        s.wait_until(
            lambda: s.prom_scalar(f"job:http_error_ratio:rate1m{{{app}}}") is not None,
            90,
            desc="recording rules",
        )
        return "job:http_error_ratio:rate1m is being produced"

    def datasources():
        data = s.get_json(f"{s.URLS['grafana']}/api/datasources", auth=s.GRAFANA_AUTH)
        names = {d["name"] for d in data}
        assert {"Prometheus", "Loki", "Alertmanager"} <= names, f"datasources: {sorted(names)}"
        for uid in ("prometheus", "loki"):
            s.wait_until(
                lambda u=uid: (
                    s.get_json(
                        f"{s.URLS['grafana']}/api/datasources/uid/{u}/health", auth=s.GRAFANA_AUTH
                    ).get("status")
                    == "OK"
                ),
                90,
                desc=f"Grafana {uid} datasource healthy",
            )
        return "Prometheus, Loki, Alertmanager provisioned; Prometheus and Loki healthy"

    def dashboards():
        found = s.wait_until(
            lambda: (
                {
                    d["title"]
                    for d in s.get_json(
                        f"{s.URLS['grafana']}/api/search?type=dash-db", auth=s.GRAFANA_AUTH
                    )
                }
                >= DASHBOARDS
            ),
            60,
            desc="dashboards provisioned",
        )
        return f"{len(DASHBOARDS)} dashboards provisioned" if found else ""

    def query_through_grafana():
        body = {
            "queries": [
                {
                    "refId": "A",
                    "datasource": {"uid": "prometheus", "type": "prometheus"},
                    "expr": f"up{{{app}}}",
                    "instant": True,
                }
            ],
            "from": "now-5m",
            "to": "now",
        }
        status, text = s.http(
            "POST", f"{s.URLS['grafana']}/api/ds/query", body, auth=s.GRAFANA_AUTH
        )
        assert status == 200, f"HTTP {status}: {text[:200]}"
        assert json.loads(text)["results"]["A"]["frames"], "no frames returned"
        return "Grafana -> Prometheus query returned data"

    def logs_in_loki():
        lines = s.wait_until(
            lambda: loki_lines('{service="demo-app"}'), 120, desc="demo-app logs in Loki"
        )
        return f"{len(lines)} demo-app log lines found (Alloy -> Loki)"

    for name, fn in [
        ("Custom application metrics collected", custom_metrics),
        ("Recording rules evaluated", recording_rules),
        ("Grafana datasources provisioned and healthy", datasources),
        ("Grafana dashboards provisioned as code", dashboards),
        ("Grafana can query Prometheus", query_through_grafana),
        ("Container logs reach Loki via Alloy", logs_in_loki),
    ]:
        report.run(name, fn)


def phase_baseline(report):
    def check():
        text, data = baseline.generate("2m")
        (ARTIFACTS / "baseline.md").write_text(text, encoding="utf-8")
        assert data["error_ratio_p99"] is not None, "no baseline data"
        assert data["error_ratio_p99"] < baseline.ERROR_THRESHOLD, (
            f"baseline error ratio {data['error_ratio_p99']:.3f} >= threshold"
        )
        assert data["p95_latency_p99"] < baseline.LATENCY_THRESHOLD, (
            f"baseline p95 {data['p95_latency_p99']:.3f}s >= threshold"
        )
        # Only application alerts are asserted: infra alerts (HostHighCpu, TargetDown for the
        # optional cAdvisor) can legitimately fire on a loaded shared CI runner.
        firing = s.firing_alerts() & (INCIDENT_ALERTS | {"ServiceDown"})
        assert not firing, f"application alerts firing on healthy traffic: {sorted(firing)}"
        return f"error p99 {data['error_ratio_p99'] * 100:.2f}% / p95 {data['p95_latency_p99'] * 1000:.0f}ms, no alerts firing"

    report.run("Healthy baseline is below thresholds and quiet", check)


def phase_incident(report):
    s.set_chaos(error_rate=0.4, latency_ms=800)
    injected = time.time()
    print("--- incident injected: 40% errors + 800ms latency", flush=True)

    def prom_fires():
        firing = s.wait_until(
            lambda: INCIDENT_ALERTS <= s.firing_alerts() and s.firing_alerts(),
            FIRE_TIMEOUT,
            interval=5,
            desc=f"{sorted(INCIDENT_ALERTS)} firing in Prometheus",
        )
        assert "ServiceDown" not in firing, "ServiceDown must not fire while the service is up"
        return f"firing after {time.time() - injected:.0f}s: {sorted(firing)}"

    def am_receives():
        s.wait_until(
            lambda: INCIDENT_ALERTS <= alertmanager_active(),
            90,
            desc="alerts active in Alertmanager",
        )
        return "alerts active in Alertmanager"

    def recorder_firing():
        s.wait_until(
            lambda: recorder_has("firing", INCIDENT_ALERTS),
            90,
            desc="firing events in incident history",
        )
        return "firing events written to incident history"

    def error_logs():
        lines = s.wait_until(
            lambda: loki_lines('{service="demo-app"} | json | status >= 500', 5),
            90,
            desc="error logs in Loki",
        )
        return f"{len(lines)} 5xx log lines correlate with the metric spike"

    for name, fn in [
        ("Incident: alerts FIRE in Prometheus", prom_fires),
        ("Incident: alerts reach Alertmanager", am_receives),
        ("Incident: webhook receiver records firing events", recorder_firing),
        ("Incident: Loki holds the matching 5xx logs", error_logs),
    ]:
        report.run(name, fn)

    s.reset_chaos()
    recovered = time.time()
    print("--- incident cleared", flush=True)

    def prom_resolves():
        s.wait_until(
            lambda: no_alert_states(INCIDENT_ALERTS),
            RESOLVE_TIMEOUT,
            interval=5,
            desc="alerts resolved in Prometheus",
        )
        return f"resolved after {time.time() - recovered:.0f}s"

    def am_clears():
        s.wait_until(
            lambda: not (INCIDENT_ALERTS & alertmanager_active()),
            90,
            desc="alerts cleared in Alertmanager",
        )
        return "alerts no longer active in Alertmanager"

    def recorder_resolved():
        s.wait_until(
            lambda: recorder_has("resolved", INCIDENT_ALERTS),
            120,
            desc="resolved events in incident history",
        )
        return "resolved events written to incident history"

    for name, fn in [
        ("Recovery: alerts RESOLVE in Prometheus", prom_resolves),
        ("Recovery: Alertmanager clears the alerts", am_clears),
        ("Recovery: webhook receiver records resolved events", recorder_resolved),
    ]:
        report.run(name, fn)


def phase_outage(report):
    def stop_and_fire():
        compose("stop", "demo-app")
        s.wait_until(
            lambda: "ServiceDown" in s.firing_alerts(), 120, interval=3, desc="ServiceDown firing"
        )
        s.wait_until(
            lambda: "ServiceDown" in alertmanager_active(), 60, desc="ServiceDown in Alertmanager"
        )
        s.wait_until(
            lambda: recorder_has("firing", {"ServiceDown"}), 60, desc="ServiceDown event recorded"
        )
        return "ServiceDown fired and was recorded"

    def start_and_resolve():
        compose("start", "demo-app")
        s.wait_until(ok_200(f"{s.URLS['app']}/healthz"), 90, desc="demo-app healthy again")
        s.wait_until(
            lambda: "ServiceDown" not in s.prom_alerts(),
            120,
            interval=3,
            desc="ServiceDown resolved",
        )
        s.wait_until(
            lambda: recorder_has("resolved", {"ServiceDown"}), 90, desc="ServiceDown resolved event"
        )
        return "ServiceDown resolved after restart"

    if report.run("Outage: stopping demo-app fires ServiceDown", stop_and_fire):
        report.run("Outage: restarting demo-app resolves ServiceDown", start_and_resolve)
    else:
        compose("start", "demo-app")  # never leave the stack broken


def phase_reports(report, started):
    window = f"{int(time.time() - started) + 120}s"

    def availability():
        text, data = availability_report.generate(window)
        (ARTIFACTS / "availability.md").write_text(text, encoding="utf-8")
        assert data["scrape_availability"] is not None, "no availability data"
        assert data["errors"] > 0, "no 5xx recorded although errors were injected"
        if RUN_OUTAGE:
            assert data["scrape_availability"] < 1, "availability should dip during the outage"
        return f"availability {data['scrape_availability'] * 100:.2f}%, {data['errors']:.0f} errors / {data['requests']:.0f} requests"

    def timeline():
        text, incidents = incident_timeline.generate(window)
        (ARTIFACTS / "timeline.md").write_text(text, encoding="utf-8")
        names = {i["alertname"] for i in incidents}
        expected = INCIDENT_ALERTS | ({"ServiceDown"} if RUN_OUTAGE else set())
        assert expected <= names, f"timeline has {sorted(names)}, expected {sorted(expected)}"
        assert all(i["duration_s"] > 0 for i in incidents)
        return f"{len(incidents)} incident interval(s) reconstructed from stored metrics"

    def history():
        events = recorder_events()
        (ARTIFACTS / "incident-history.json").write_text(
            json.dumps(events, indent=2), encoding="utf-8"
        )
        assert any(e["runbook_url"] for e in events), "events carry no runbook link"
        return f"{len(events)} events in incident history"

    report.run("Availability report generated from metrics", availability)
    report.run("Incident timeline reconstructed from metrics", timeline)
    report.run("Incident history exported", history)


def main():
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    report, started = Report(), time.time()
    stop, load_stats = threading.Event(), {}

    if not phase_stack_ready(report):
        return finish(report, stop, load_stats, None)

    load = threading.Thread(
        target=lambda: load_stats.update(loadgen.run_load(stop, rps=4.0)), daemon=True
    )
    load.start()
    print("--- load generator started (4 req/s)", flush=True)
    try:
        phase_metrics_and_grafana(report)
        remaining = 80 - (time.time() - started)
        if remaining > 0:
            time.sleep(remaining)  # give the 1m rate windows time to fill with healthy traffic
        phase_baseline(report)
        phase_incident(report)
        if RUN_OUTAGE:
            phase_outage(report)
        phase_reports(report, started)
    finally:
        try:
            s.reset_chaos()  # never leave fault injection enabled
        except Exception as exc:  # noqa: BLE001 - app may be down if an earlier phase aborted
            print(f"cleanup: could not reset chaos ({exc})", flush=True)
    return finish(report, stop, load_stats, load)


def finish(report, stop, load_stats, load):
    stop.set()
    if load:
        load.join(timeout=20)
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    (ARTIFACTS / "e2e-results.json").write_text(json.dumps(report.rows, indent=2), encoding="utf-8")
    (ARTIFACTS / "e2e-summary.md").write_text(report.markdown(), encoding="utf-8")
    print(f"\nload generator statuses: {dict(load_stats)}")
    print(f"{len(report.rows) - len(report.failed)}/{len(report.rows)} checks passed")
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
