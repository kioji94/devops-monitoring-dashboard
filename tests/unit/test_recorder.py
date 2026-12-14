import json
import threading
import urllib.request

import pytest
from recorder import make_server

PAYLOAD = {
    "groupKey": '{}:{alertname="HighErrorRate"}',
    "alerts": [
        {
            "status": "firing",
            "labels": {"alertname": "HighErrorRate", "severity": "critical", "job": "demo-app"},
            "annotations": {"summary": "5xx ratio high", "runbook_url": "docs/runbook.md#x"},
            "startsAt": "2026-12-12T10:00:00Z",
            "endsAt": "0001-01-01T00:00:00Z",
            "fingerprint": "abc123",
        }
    ],
}


@pytest.fixture
def server(tmp_path):
    srv, store = make_server(str(tmp_path / "incidents.jsonl"), host="127.0.0.1", port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", store, tmp_path
    srv.shutdown()
    srv.server_close()


def call(url, data=None):
    req = urllib.request.Request(url, method="POST" if data is not None else "GET")
    if data is not None:
        req.data = json.dumps(data).encode()
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.loads(resp.read()) if "json" in resp.headers["Content-Type"] else resp.read()


def test_webhook_is_recorded_and_listed(server):
    base, _store, _ = server
    assert call(f"{base}/webhook", PAYLOAD) == {"recorded": 1}
    events = call(f"{base}/incidents")
    assert len(events) == 1
    assert events[0]["alertname"] == "HighErrorRate"
    assert events[0]["status"] == "firing"
    assert events[0]["severity"] == "critical"
    assert events[0]["runbook_url"] == "docs/runbook.md#x"


def test_resolved_event_is_appended_and_persisted_to_disk(server):
    base, _store, tmp_path = server
    call(f"{base}/webhook", PAYLOAD)
    resolved = json.loads(json.dumps(PAYLOAD))
    resolved["alerts"][0]["status"] = "resolved"
    call(f"{base}/webhook", resolved)
    lines = (tmp_path / "incidents.jsonl").read_text().strip().splitlines()
    assert [json.loads(line)["status"] for line in lines] == ["firing", "resolved"]


def test_limit_returns_newest(server):
    base, _store, _ = server
    for _ in range(3):
        call(f"{base}/webhook", PAYLOAD)
    assert len(call(f"{base}/incidents?limit=2")) == 2


def test_metrics_counts_events(server):
    base, _store, _ = server
    call(f"{base}/webhook", PAYLOAD)
    text = call(f"{base}/metrics").decode()
    assert "incident_webhooks_received_total 1" in text
    assert 'incident_events_recorded_total{status="firing"} 1' in text


def test_history_survives_restart(tmp_path):
    path = str(tmp_path / "i.jsonl")
    srv, store = make_server(path, host="127.0.0.1", port=0)
    store.record(PAYLOAD)
    srv.server_close()
    _srv2, store2 = make_server(path, host="127.0.0.1", port=0)
    assert len(store2.list()) == 1
    _srv2.server_close()


def test_bad_json_and_unknown_path(server):
    base, _store, _ = server
    req = urllib.request.Request(f"{base}/webhook", data=b"{nope", method="POST")
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=5)
    assert exc.value.code == 400
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(f"{base}/nope", timeout=5)
    assert exc.value.code == 404
