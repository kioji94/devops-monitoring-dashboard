# DevOps Monitoring and Alerting Dashboard

[![GitHub CI](https://github.com/<github-user>/devops-monitoring-dashboard/actions/workflows/ci.yml/badge.svg)](https://github.com/<github-user>/devops-monitoring-dashboard/actions/workflows/ci.yml)
[![GitLab CI](https://gitlab.com/<gitlab-user>/devops-monitoring-dashboard/badges/main/pipeline.svg)](https://gitlab.com/<gitlab-user>/devops-monitoring-dashboard/-/pipelines)

A complete Prometheus + Grafana observability stack around an instrumented demo service:
**custom application metrics, alert rules, dashboards as code, log correlation with Loki, and an
incident history**, with a CI pipeline (GitHub Actions and GitLab CI) that proves the whole thing
works by *causing real incidents* and checking that they are detected, notified, recorded and
resolved.

> Replace `<github-user>` / `<gitlab-user>` in the badges after creating the repositories.

## Quick start

```bash
docker compose up -d --build          # first build takes a few minutes
python scripts/loadgen.py --duration 600 &   # steady traffic (stdlib only, no pip needed)
```

| UI | URL | Login |
|---|---|---|
| Grafana | http://localhost:3000 | admin / admin (`GRAFANA_ADMIN_PASSWORD` to override); anonymous viewer enabled |
| Prometheus | http://localhost:9090 | |
| Alertmanager | http://localhost:9093 | |
| Incident history | http://localhost:8081/incidents | |
| Demo app + metrics | http://localhost:8000 , `/metrics` | |

Optional per-container metrics (cAdvisor): `docker compose --profile cadvisor up -d`.

Open Grafana > **Monitoring Lab** folder: *Service Overview*, *Infrastructure*, *Alerts, Incidents and Logs*.

## Create an incident

```bash
python scripts/chaos.py set --error-rate 0.4 --latency-ms 800   # break the service
# ~1-2 min later: HighErrorRate (critical) and HighLatencyP95 (warning) fire
curl -s localhost:8081/incidents | jq '.[] | {status, alertname, severity, starts_at}'
python scripts/chaos.py reset                                    # recover; alerts resolve

docker compose stop demo-app      # outage: ServiceDown fires after 15s
docker compose start demo-app
```

Afterwards, reconstruct what happened from stored metrics:

```bash
python scripts/incident_timeline.py --window 1h
python scripts/availability_report.py --window 1h --slo 0.995
python scripts/baseline.py --window 10m
```

## What the CI proves

Both pipelines run on **every push and every pull request / merge request**:

| Stage | Checks |
|---|---|
| Lint and unit | ruff, yamllint; dashboards regenerate byte-identical; every alert has severity, summary, `for`, and a runbook section; all PromQL parses; 79 unit tests for the app, webhook recorder and report maths |
| Validate configs | `promtool check config`, **`promtool test rules`** (alerts fire/stay quiet on synthetic series), `amtool check-config`, Loki `-verify-config`, Alloy syntax, `docker compose config` |
| End-to-end | Builds and starts the **real stack**, then: every component ready and every target scraped; custom metrics present; Grafana datasources and 3 dashboards provisioned and able to query; logs reach Loki; healthy baseline stays under thresholds with no app alerts; **injected incident fires alerts in Prometheus, reaches Alertmanager and is written to the incident history, with matching 5xx logs in Loki**; recovery resolves everything; stopping the app fires `ServiceDown` and restarting resolves it; availability report and incident timeline reconstructed from metrics |

The end-to-end job uploads `e2e-evidence` (results table, availability report, incident timeline,
baseline table, raw incident history JSON) as a build artifact, and GitHub also shows them in the
job summary.

Run the same checks locally:

```bash
make install lint test      # fast, no Docker
make validate               # promtool / amtool in containers
make up && make e2e         # full stack end-to-end (about 10 minutes)
```

## Layout

```
app/                  instrumented Flask service (+ /chaos fault injection)
incident-recorder/    Alertmanager webhook receiver -> incident history (JSONL)
prometheus/           prometheus.yml, rules/recording.yml, rules/alerts.yml
alertmanager/         routing, grouping, inhibition, webhook receiver
loki/ alloy/          log storage and shipping
grafana/              provisioning + generated dashboards (scripts/build_dashboards.py)
docker/               Dockerfiles that bake configs into images (CI-friendly)
scripts/              loadgen, chaos, e2e_test, reports (stdlib only)
tests/                unit tests + promtool rule tests
docs/                 architecture, thresholds rationale, runbook
.github/workflows/    GitHub Actions
.gitlab-ci.yml        GitLab CI
```

See [docs/architecture.md](docs/architecture.md), [docs/thresholds.md](docs/thresholds.md) and
[docs/runbook.md](docs/runbook.md).

## Publishing to GitHub and GitLab

```bash
git init -b main && git add . && git commit -m "Add monitoring and alerting stack with CI"

git remote add github git@github.com:<github-user>/devops-monitoring-dashboard.git
git remote add gitlab git@gitlab.com:<gitlab-user>/devops-monitoring-dashboard.git
git push -u github main
git push -u gitlab main

# or push to both with one command:
git remote add origin git@github.com:<github-user>/devops-monitoring-dashboard.git
git remote set-url --add --push origin git@github.com:<github-user>/devops-monitoring-dashboard.git
git remote set-url --add --push origin git@gitlab.com:<gitlab-user>/devops-monitoring-dashboard.git
git push -u origin main
```

GitLab note: the end-to-end job needs a runner that allows privileged Docker-in-Docker (GitLab.com
shared runners do).

## Security notes

- Grafana's default `admin/admin` is for the lab only: set `GRAFANA_ADMIN_PASSWORD` and disable anonymous access for anything shared.
- The `/chaos` endpoint is unauthenticated by design here; never expose the demo app publicly.
- Alloy mounts the Docker socket, which grants control of the Docker daemon: lab use only.
- Slack/email receivers: use `api_url_file` (a mounted secret), never commit webhook URLs.
