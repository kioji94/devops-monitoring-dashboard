"""Shared helpers for the ops scripts (stdlib only)."""

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

HOST = os.getenv("STACK_HOST", "localhost")  # "docker" when run inside GitLab dind
URLS = {
    "app": f"http://{HOST}:8000",
    "prometheus": f"http://{HOST}:9090",
    "alertmanager": f"http://{HOST}:9093",
    "grafana": f"http://{HOST}:3000",
    "loki": f"http://{HOST}:3100",
    "recorder": f"http://{HOST}:8081",
    "cadvisor": f"http://{HOST}:8082",
}
GRAFANA_AUTH = ("admin", os.getenv("GRAFANA_ADMIN_PASSWORD", "admin"))
APP_JOB = 'job="demo-app"'


def http(method, url, json_body=None, auth=None, timeout=10):
    """Return (status, body_text). HTTP error statuses are returned, not raised."""
    headers, data = {}, None
    if json_body is not None:
        data = json.dumps(json_body).encode()
        headers["Content-Type"] = "application/json"
    if auth:
        token = base64.b64encode(f"{auth[0]}:{auth[1]}".encode()).decode()
        headers["Authorization"] = f"Basic {token}"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


def get_json(url, auth=None, timeout=10):
    status, body = http("GET", url, auth=auth, timeout=timeout)
    if status >= 400:
        raise RuntimeError(f"GET {url} -> HTTP {status}: {body[:200]}")
    return json.loads(body)


def wait_until(fn, timeout, interval=3.0, desc="condition"):
    """Poll fn() until it returns something truthy; return that value or raise TimeoutError."""
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        try:
            value = fn()
            if value:
                return value
        except Exception as exc:  # noqa: BLE001 - polling tolerates transient failures
            last_error = exc
        time.sleep(interval)
    raise TimeoutError(
        f"timed out after {timeout}s waiting for {desc}"
        + (f" (last error: {last_error})" if last_error else "")
    )


def prom_query(expr, at=None):
    params = {"query": expr}
    if at is not None:
        params["time"] = at
    data = get_json(f"{URLS['prometheus']}/api/v1/query?{urllib.parse.urlencode(params)}")
    if data["status"] != "success":
        raise RuntimeError(f"query failed: {expr}: {data}")
    return data["data"]["result"]


def prom_scalar(expr, default=None):
    """First sample of an instant query as float, or default when there is no data / NaN."""
    result = prom_query(expr)
    if not result:
        return default
    value = float(result[0]["value"][1])
    return default if value != value else value


def prom_range(expr, start, end, step):
    params = {"query": expr, "start": start, "end": end, "step": step}
    data = get_json(
        f"{URLS['prometheus']}/api/v1/query_range?{urllib.parse.urlencode(params)}", timeout=30
    )
    if data["status"] != "success":
        raise RuntimeError(f"range query failed: {expr}: {data}")
    return data["data"]["result"]


def prom_alerts():
    """Alerts known to Prometheus as {alertname: state} (firing wins over pending)."""
    alerts = get_json(f"{URLS['prometheus']}/api/v1/alerts")["data"]["alerts"]
    states = {}
    for alert in alerts:
        name, state = alert["labels"]["alertname"], alert["state"]
        if states.get(name) != "firing":
            states[name] = state
    return states


def firing_alerts():
    return {name for name, state in prom_alerts().items() if state == "firing"}


def set_chaos(error_rate=0.0, latency_ms=0):
    status, body = http(
        "POST", f"{URLS['app']}/chaos", {"error_rate": error_rate, "latency_ms": latency_ms}
    )
    if status != 200:
        raise RuntimeError(f"chaos update failed: HTTP {status} {body}")
    return json.loads(body)


def reset_chaos():
    status, body = http("DELETE", f"{URLS['app']}/chaos")
    if status != 200:
        raise RuntimeError(f"chaos reset failed: HTTP {status} {body}")
    return json.loads(body)
