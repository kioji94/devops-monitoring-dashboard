"""Alertmanager webhook receiver that keeps an append-only incident history.

POST /webhook   Alertmanager webhook payload -> one JSON line per alert in INCIDENT_LOG
GET  /incidents recorded alert events (newest last); ?limit=N
GET  /healthz   liveness
GET  /metrics   Prometheus exposition of the recorder's own counters
"""

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


class IncidentStore:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.events = []
        self.webhooks = 0
        self.counts = {"firing": 0, "resolved": 0}
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                self.events = [json.loads(line) for line in fh if line.strip()]

    @staticmethod
    def to_event(alert, payload):
        labels = alert.get("labels", {})
        annotations = alert.get("annotations", {})
        return {
            "received_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "status": alert.get("status", "unknown"),
            "alertname": labels.get("alertname", "unknown"),
            "severity": labels.get("severity", "none"),
            "job": labels.get("job", ""),
            "instance": labels.get("instance", ""),
            "summary": annotations.get("summary", ""),
            "runbook_url": annotations.get("runbook_url", ""),
            "starts_at": alert.get("startsAt", ""),
            "ends_at": alert.get("endsAt", ""),
            "fingerprint": alert.get("fingerprint", ""),
            "group_key": payload.get("groupKey", ""),
        }

    def record(self, payload):
        added = []
        with self.lock:
            self.webhooks += 1
            with open(self.path, "a", encoding="utf-8") as fh:
                for alert in payload.get("alerts", []):
                    event = self.to_event(alert, payload)
                    fh.write(json.dumps(event) + "\n")
                    self.events.append(event)
                    self.counts[event["status"]] = self.counts.get(event["status"], 0) + 1
                    added.append(event)
        return added

    def list(self, limit=None):
        with self.lock:
            events = list(self.events)
        return events[-limit:] if limit else events

    def metrics_text(self):
        with self.lock:
            lines = [
                "# HELP incident_webhooks_received_total Alertmanager webhook calls received.",
                "# TYPE incident_webhooks_received_total counter",
                f"incident_webhooks_received_total {self.webhooks}",
                "# HELP incident_events_recorded_total Alert events stored, by status.",
                "# TYPE incident_events_recorded_total counter",
            ]
            for status, count in sorted(self.counts.items()):
                lines.append(f'incident_events_recorded_total{{status="{status}"}} {count}')
        return "\n".join(lines) + "\n"


def make_handler(store):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, body, content_type="application/json"):
            data = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802
            url = urlparse(self.path)
            if url.path == "/healthz":
                self._send(200, json.dumps({"status": "ok"}))
            elif url.path == "/incidents":
                query = parse_qs(url.query)
                limit = int(query["limit"][0]) if "limit" in query else None
                self._send(200, json.dumps(store.list(limit)))
            elif url.path == "/metrics":
                self._send(200, store.metrics_text(), "text/plain; version=0.0.4")
            else:
                self._send(404, json.dumps({"error": "not found"}))

        def do_POST(self):  # noqa: N802
            if urlparse(self.path).path != "/webhook":
                self._send(404, json.dumps({"error": "not found"}))
                return
            length = int(self.headers.get("Content-Length", 0))
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                self._send(400, json.dumps({"error": "invalid JSON"}))
                return
            added = store.record(payload)
            self._send(200, json.dumps({"recorded": len(added)}))

        def log_message(self, fmt, *args):
            print(json.dumps({"level": "info", "msg": fmt % args}), flush=True)

    return Handler


def make_server(path, host="0.0.0.0", port=8080):  # noqa: S104
    store = IncidentStore(path)
    return ThreadingHTTPServer((host, port), make_handler(store)), store


if __name__ == "__main__":
    server, _ = make_server(os.getenv("INCIDENT_LOG", "/data/incidents.jsonl"))
    server.serve_forever()
