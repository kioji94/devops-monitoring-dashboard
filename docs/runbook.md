# Runbook

One section per alert. Section titles equal the alert names: a unit test checks that every
alert's `runbook_url` points at a section here.

Common first steps: open the **Service Overview** dashboard (http://localhost:3000), check
**Alerts, Incidents and Logs**, then `curl -s localhost:8081/incidents | jq` for the history.

## ServiceDown

**Meaning:** Prometheus cannot scrape `demo-app` (`up == 0` for 15s). Critical.

**Diagnose**
```bash
docker compose ps demo-app
docker compose logs --tail=100 demo-app
curl -fsS localhost:8000/healthz
```
**Fix:** `docker compose up -d demo-app`. If it crash-loops, read the logs for a traceback; if the
container is up but unreachable, check the Prometheus *Targets* page for the scrape error.

**Verify:** the alert resolves within ~30s of the target returning `up == 1`; a `resolved` event appears in the incident history.

**Note:** while this alert fires, `warning` alerts for the same job are inhibited (see `inhibit_rules` in `alertmanager.yml`).

## HighErrorRate

**Meaning:** more than 5% of requests returned 5xx over 1 minute, sustained for 1 minute, with enough traffic (>0.2 req/s) to be meaningful. Critical.

**Diagnose**
```bash
# which endpoint / status?
curl -s 'localhost:9090/api/v1/query?query=sum+by+(endpoint,status)(rate(http_requests_total{status=~"5.."}[1m]))' | jq
# matching log lines (Grafana > Explore > Loki)
{service="demo-app"} | json | status >= 500
# is fault injection on? (demo only)
python scripts/chaos.py show
```
**Fix:** roll back the last deploy or fix the failing dependency. In the lab, `python scripts/chaos.py reset`.

**Verify:** the 5xx ratio panel drops below 1%; the alert resolves about a minute later because the rate window is 1m.

## HighLatencyP95

**Meaning:** p95 request latency above 500ms for 1 minute, with enough traffic. Warning.

**Diagnose**
```bash
python scripts/chaos.py show
# slowest endpoint
curl -s 'localhost:9090/api/v1/query?query=histogram_quantile(0.95,sum+by+(endpoint,le)(rate(http_request_duration_seconds_bucket[1m])))' | jq
```
Check *in-flight requests* and *app CPU* on the Service Overview dashboard: rising in-flight requests with flat CPU means a slow dependency; rising CPU means the app is the bottleneck.

**Fix:** remove the slow dependency or scale out. In the lab, `python scripts/chaos.py reset`.

## TargetDown

**Meaning:** a monitoring-stack component (not the app) stopped answering scrapes for 1 minute. Warning. You are partly blind: alerts and dashboards may be incomplete.

**Diagnose / fix**
```bash
curl -s localhost:9090/api/v1/targets | jq '.data.activeTargets[] | select(.health!="up") | {job: .labels.job, error: .lastError}'
docker compose up -d <service>
```
`cadvisor` is an optional compose profile (`docker compose --profile cadvisor up -d`) and is excluded from this alert. Without it, only the container panels on the Infrastructure dashboard are empty.

## HostHighCpu

**Meaning:** host CPU above 85% for 2 minutes. Warning.

**Diagnose:** `docker stats --no-stream`, then the *Container CPU* panel on the Infrastructure dashboard.

**Fix:** find the heaviest container; add capacity or reduce load. In the lab, stop `scripts/loadgen.py`.
