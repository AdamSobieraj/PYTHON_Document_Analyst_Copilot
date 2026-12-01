"""Unit: the release (CD) contract — GHCR push on tag + compose image knob.

Parses the checked-in workflow/compose YAML (no infrastructure needed)
so a deploy regression (missing ``packages: write``, wrong tag pattern,
hard-coded image) fails the gate instead of the deploy.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]


def _release_workflow() -> dict[Any, Any]:
    path = REPO_ROOT / ".github" / "workflows" / "release.yml"
    loaded: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict), "release.yml must be a mapping"
    return loaded


def _trigger_block(workflow: dict[Any, Any]) -> dict[Any, Any]:
    # PyYAML 1.1 parses the bare ``on:`` key as boolean True.
    for key in ("on", True):
        value: Any = workflow.get(key)
        if isinstance(value, dict):
            return value
    raise AssertionError("release workflow has no `on:` trigger block")


def _compose_services() -> dict[str, Any]:
    loaded: object = yaml.safe_load((REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    assert isinstance(loaded, dict), "docker-compose.yml must be a mapping"
    services = loaded.get("services")
    assert isinstance(services, dict), "docker-compose.yml must define services"
    return services


def _build_step(workflow: dict[Any, Any]) -> dict[Any, Any]:
    job = workflow["jobs"]["image"]
    for step in job["steps"]:
        if isinstance(step, dict) and "docker/build-push-action" in str(step.get("uses", "")):
            return step
    raise AssertionError("release workflow has no docker/build-push-action step")


def test_releases_on_version_tags() -> None:
    push = _trigger_block(_release_workflow()).get("push")
    assert isinstance(push, dict)
    assert push.get("tags") == ["v*"]


def test_workflow_has_permission_to_push_packages() -> None:
    permissions = _release_workflow().get("permissions")
    assert isinstance(permissions, dict)
    assert permissions.get("packages") == "write"


def test_build_step_pushes_tagged_and_latest_to_ghcr() -> None:
    step = _build_step(_release_workflow())
    with_ = step.get("with")
    assert isinstance(with_, dict)
    assert with_.get("push") is True
    tags = str(with_.get("tags", ""))
    assert "ghcr.io/adamsobieraj/iso-insight-api:" in tags
    assert "github.ref_name" in tags
    assert "ghcr.io/adamsobieraj/iso-insight-api:latest" in tags


def test_compose_services_use_the_image_env_knob() -> None:
    services = _compose_services()
    for name in ("api", "worker"):
        service = services.get(name)
        assert isinstance(service, dict), f"compose must define the {name} service"
        assert service.get("image") == "${ISO_INSIGHT_IMAGE:-iso-insight-api:latest}"
