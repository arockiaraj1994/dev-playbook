"""Keep the downloadable Compose file and registry tags aligned with the app."""

import runpy
import tomllib
from pathlib import Path

import pytest
import yaml

import server

ROOT = Path(__file__).resolve().parents[2]
image_tags = runpy.run_path(str(ROOT / "scripts/image_tags.py"))["image_tags"]


def test_candidate_has_no_stable_alias() -> None:
    assert image_tags("3.0.0rc1", "v3.0.0-rc.1", []) == ["3.0.0-rc.1"]


@pytest.mark.parametrize("ref", ["v3.0.0", "v3.0.0rc1", "v3.0.0-rc.2", "plugin-v0.5.0"])
def test_wrong_tag_rejected(ref: str) -> None:
    with pytest.raises(ValueError):
        image_tags("3.0.0rc1", ref, [])


def test_stable_aliases_do_not_move_backwards() -> None:
    refs = ["v3.1.0", "v4.0.0-rc.1", "plugin-v9.0.0"]
    assert image_tags("3.1.0", "v3.1.0", refs) == ["3.1.0", "3", "latest"]
    assert image_tags("3.0.2", "v3.0.2", refs) == ["3.0.2"]
    assert image_tags("2.1.2", "v2.1.2", refs) == ["2.1.2", "2"]


def test_default_image_matches_server_and_needs_no_checkout() -> None:
    version = tomllib.loads((ROOT / "mcp/pyproject.toml").read_text())["project"]["version"]
    assert version == server.SERVER_VERSION
    service = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]["dev-playbook"]
    assert "build" not in service
    image = service["image"].removeprefix("${PLAYBOOK_IMAGE:-").removesuffix("}")
    assert image.startswith("ghcr.io/arockiaraj1994/dev-playbook:")
    tag = image.split(":")[1]
    assert image_tags(version, f"v{tag}", [])[0] == tag
    assert image in (ROOT / "README.md").read_text()
    assert service["volumes"] == ["playbook-data:/data"]
    assert service["ports"] == ["127.0.0.1:${MCP_PORT:-8420}:3000"]
    assert service["environment"]["MCP_LOCAL_CONTAINER"] == "true"
