"""Build from a used checkout in isolation and inspect both release formats."""

from __future__ import annotations

import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "mcp"
REQUIRED = {
    "server.py",
    "oauth_resource.py",
    "oauth_server.py",
    "oauth_store.py",
    "dashboard/templates/oauth_consent.html",
    "dashboard/static/consent.css",
    "dashboard/studio.py",
    "dashboard/templates/studio.html",
    "dashboard/static/studio.js",
    "dashboard/static/studio.css",
    "dashboard/static/playbook.svg",
    "dashboard/static/workspace.css",
    "dashboard/static/overview.js",
    "dashboard/static/mark.svg",
    "dashboard/static/handbook.svg",
    "dashboard/static/fonts/dm-sans-latin-wght-normal.woff2",
    "dashboard/static/fonts/LICENSE",
    "dashboard/templates/base.html",
    "tools/scaffold.py",
    "templates/base/pack.yaml",
    "dashboard/static/vendor/purify.min.js",
}


def check_files(paths: set[str]) -> None:
    missing = REQUIRED - paths
    private = {
        p
        for p in paths
        if p.startswith(("tests/", "data/", ".env"))
        or p.endswith((".db", ".db-shm", ".db-wal", ".sqlite", ".pyc"))
    }
    if private or missing:
        raise SystemExit(f"Unexpected package contents: {private=}, {missing=}")


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / "mcp"
        shutil.copytree(
            SOURCE,
            source,
            ignore=shutil.ignore_patterns(
                ".venv", "data", "dist", "__pycache__", ".*cache", "*.db*", "*.sqlite*", ".env*"
            ),
        )
        (source / "data").mkdir()
        for name in [
            "data/metrics.db",
            "data/metrics.db-wal",
            "data/private.json",
            "data/metrics.db-shm",
            ".env",
            "dashboard/local.sqlite",
        ]:
            (source / name).write_text("synthetic release check")
        out = root / "out"
        subprocess.run(["uv", "build", "--out-dir", str(out)], cwd=source, check=True)
        with zipfile.ZipFile(next(out.glob("*.whl"))) as wheel:
            check_files({n.removeprefix("./") for n in wheel.namelist()})
        with tarfile.open(next(out.glob("*.tar.gz"))) as archive:
            check_files({n.split("/", 1)[1] for n in archive.getnames() if "/" in n})
        print("Wheel and source archive include runtime assets and exclude test state.")


if __name__ == "__main__":
    main()
