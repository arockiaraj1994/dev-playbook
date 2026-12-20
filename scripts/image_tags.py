"""Map the server's Python version to GHCR tags, including safe stable aliases."""

import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STABLE = r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"


def image_tags(version: str, ref: str, existing: list[str]) -> list[str]:
    match = re.fullmatch(STABLE + r"(?:rc([1-9][0-9]*))?", version)
    if not match:
        raise ValueError(f"Unsupported server version {version!r}")
    major, minor, patch, rc = match.groups()
    tag = f"{major}.{minor}.{patch}"
    if rc:
        tag += f"-rc.{rc}"
    if ref != f"v{tag}":
        raise ValueError(f"Expected v{tag} for server {version}, got {ref!r}")
    if rc:
        return [tag]

    # A patch to an older release line must never move latest backwards.
    current = (int(major), int(minor), int(patch))
    stable_versions = [
        tuple(map(int, m.groups()))
        for other in existing
        if (m := re.fullmatch("v" + STABLE, other))
    ]
    tags = [tag]
    if not any(v > current and v[0] == current[0] for v in stable_versions):
        tags.append(major)
    if not any(v > current for v in stable_versions):
        tags.append("latest")
    return tags


if __name__ == "__main__":
    version = tomllib.loads((ROOT / "mcp/pyproject.toml").read_text())["project"]["version"]
    existing = subprocess.check_output(["git", "tag", "--list", "v*"], text=True).splitlines()
    tags = image_tags(version, sys.argv[1], existing)
    print(f"version={tags[0]}")
    print(f"tags={' '.join(tags)}")
