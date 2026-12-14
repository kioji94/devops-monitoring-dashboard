"""Static checks on alert/recording rules and dashboards (no running stack needed)."""

import json
import pathlib
import re

import pytest
import yaml
from promql_parser import parse

ROOT = pathlib.Path(__file__).resolve().parents[2]
RULE_FILES = sorted((ROOT / "prometheus" / "rules").glob("*.yml"))
DASHBOARDS = sorted((ROOT / "grafana" / "dashboards").glob("*.json"))


def all_rules():
    for path in RULE_FILES:
        for group in yaml.safe_load(path.read_text())["groups"]:
            for rule in group["rules"]:
                yield path.name, rule


def runbook_anchors():
    text = (ROOT / "docs" / "runbook.md").read_text().lower()
    return set(re.findall(r"^#{2,3}\s+(\w+)\s*$", text, flags=re.M))


@pytest.mark.parametrize("filename,rule", list(all_rules()))
def test_rule_expression_is_valid_promql(filename, rule):
    parse(rule["expr"])


@pytest.mark.parametrize("filename,rule", [r for r in all_rules() if "alert" in r[1]])
def test_every_alert_is_actionable(filename, rule):
    name = rule["alert"]
    assert rule["labels"]["severity"] in {"critical", "warning"}, name
    assert rule["annotations"].get("summary"), f"{name} has no summary"
    assert rule["annotations"].get("description"), f"{name} has no description"
    assert rule.get("for"), f"{name} has no `for:` duration (would flap)"
    link = rule["annotations"].get("runbook_url", "")
    assert link.startswith("docs/runbook.md#"), f"{name} has no runbook link"
    assert link.split("#", 1)[1] in runbook_anchors(), f"{name}: runbook section missing"


def test_alert_names_are_unique():
    names = [r["alert"] for _, r in all_rules() if "alert" in r]
    assert len(names) == len(set(names))


def dashboard_targets():
    for path in DASHBOARDS:
        dash = json.loads(path.read_text())
        for panel in dash["panels"]:
            for target in panel.get("targets", []):
                if target["datasource"]["uid"] == "prometheus":
                    yield path.name, panel["title"], target["expr"]


@pytest.mark.parametrize("filename,title,expr", list(dashboard_targets()))
def test_dashboard_prometheus_queries_are_valid(filename, title, expr):
    parse(expr.replace("$__range", "1h"))


def test_dashboards_have_unique_uids_and_panel_ids():
    uids = []
    for path in DASHBOARDS:
        dash = json.loads(path.read_text())
        uids.append(dash["uid"])
        ids = [p["id"] for p in dash["panels"]]
        assert len(ids) == len(set(ids)), path.name
    assert len(uids) == len(set(uids))


def test_alert_thresholds_match_baseline_script():
    """baseline.py compares healthy traffic against these numbers: keep them in sync."""
    import baseline

    text = (ROOT / "prometheus" / "rules" / "alerts.yml").read_text()
    assert f"> {baseline.ERROR_THRESHOLD}" in text
    assert f"> {baseline.LATENCY_THRESHOLD}" in text
