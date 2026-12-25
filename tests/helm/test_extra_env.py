"""``extraEnv`` reaches the app container, Secret references included (#1291)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

VALUES = """
extraEnv:
  - name: AZURE_USE_MSI
    value: "true"
  - name: AZURE_STORAGE_CONNECTION_STRING
    valueFrom:
      secretKeyRef:
        name: azure-storage
        key: connection-string
"""


def _render(chart_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["helm", "template", "pfactory", str(chart_dir), *args],
        capture_output=True,
        text=True,
        timeout=30,
    )


def _app_env(rendered: str) -> list[dict]:
    for doc in yaml.safe_load_all(rendered):
        if doc and doc.get("kind") == "Deployment":
            for container in doc["spec"]["template"]["spec"]["containers"]:
                if container["name"] == "pfactory":
                    return container["env"]
    raise AssertionError("no pfactory container rendered")


@pytest.mark.helm
def test_extra_env_is_appended_to_the_app_container(
    helm_available, chart_dir: Path, tmp_path: Path
) -> None:
    values = tmp_path / "values.yaml"
    values.write_text(VALUES)

    default = _render(chart_dir)
    assert default.returncode == 0, default.stderr
    extra = _render(chart_dir, "-f", str(values))
    assert extra.returncode == 0, extra.stderr

    expected = _app_env(default.stdout) + yaml.safe_load(VALUES)["extraEnv"]
    assert _app_env(extra.stdout) == expected


@pytest.mark.helm
def test_extra_env_as_a_map_is_refused(helm_available, chart_dir: Path) -> None:
    result = _render(chart_dir, "--set", "extraEnv.AZURE_USE_MSI=true")
    assert result.returncode != 0
    # Schema wording differs between Helm 3 and 4; both name the wanted type.
    assert "array" in result.stderr


@pytest.mark.helm
def test_empty_extra_env_renders_like_the_default(helm_available, chart_dir: Path) -> None:
    result = _render(chart_dir, "--set-json", "extraEnv=null")
    assert result.returncode == 0, result.stderr
    assert result.stdout == _render(chart_dir).stdout


@pytest.mark.helm
@pytest.mark.parametrize("entry", ['{"value": "x"}', '{"name": ""}', '{"name": 123}'])
def test_extra_env_entry_without_a_name_is_refused(
    helm_available, chart_dir: Path, entry: str
) -> None:
    result = _render(chart_dir, "--set-json", f"extraEnv=[{entry}]")
    assert result.returncode != 0
    assert "name" in result.stderr
