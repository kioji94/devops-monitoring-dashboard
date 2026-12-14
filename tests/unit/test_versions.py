"""The GitLab pipeline pins tool images separately from the Dockerfiles; keep them identical."""

import pathlib
import re

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]

PAIRS = {
    "PROM_IMAGE": "docker/prometheus/Dockerfile",
    "AM_IMAGE": "docker/alertmanager/Dockerfile",
    "LOKI_IMAGE": "docker/loki/Dockerfile",
    "ALLOY_IMAGE": "docker/alloy/Dockerfile",
}


def dockerfile_image(path):
    match = re.search(r"^FROM\s+(\S+)", (ROOT / path).read_text(), flags=re.M)
    return match.group(1)


def test_gitlab_ci_images_match_dockerfiles():
    variables = yaml.safe_load((ROOT / ".gitlab-ci.yml").read_text())["variables"]
    for var, dockerfile in PAIRS.items():
        assert variables[var] == dockerfile_image(dockerfile), f"{var} drifted from {dockerfile}"


def test_all_images_are_pinned_not_latest():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    images = [s["image"] for s in compose["services"].values() if "image" in s]
    images += [dockerfile_image(p) for p in PAIRS.values()]
    images.append(dockerfile_image("docker/grafana/Dockerfile"))
    for image in images:
        tag = image.rsplit(":", 1)[-1] if ":" in image else "latest"
        assert tag != "latest", f"{image} is not pinned"


def test_ci_files_trigger_on_push_and_pull_requests():
    gh = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
    triggers = gh.get("on") or gh.get(True)  # PyYAML parses the bare key `on` as boolean True
    assert "push" in triggers and "pull_request" in triggers
    rules = yaml.safe_load((ROOT / ".gitlab-ci.yml").read_text())["workflow"]["rules"]
    conditions = " ".join(r["if"] for r in rules)
    assert "merge_request_event" in conditions and "CI_COMMIT_BRANCH" in conditions
