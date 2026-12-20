"""Tests for the /dev-playbook:dev-playbook-init config helper (plugins/.../scripts/dp_init.py).

Use a loopback fixture so tests never touch user registrations or services.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

DP_INIT = (
    Path(__file__).resolve().parents[2] / "plugins" / "dev-playbook" / "scripts" / "dp_init.py"
)


def _run(args: list[str], home: Path, data: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "HOME": str(home), "CLAUDE_PLUGIN_DATA": str(data)}
    env.pop("PLAYBOOK_DB_PATH", None)
    return subprocess.run(
        [sys.executable, str(DP_INIT), *args],
        input="",
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


@pytest.fixture
def endpoint():
    class Health(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            if self.path == "/healthz":
                self.send_header("X-Dev-Playbook-Version", "3.0.0rc1")
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Health) as http:
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{http.server_port}"
        finally:
            http.shutdown()
            thread.join()


def test_preview_and_incompatible_servers_never_write(tmp_path, endpoint):
    home, data = tmp_path / "home", tmp_path / "data"
    assert _run(["--server-url", endpoint], home, data).returncode == 0
    assert _run(["--server-url", endpoint + "/old", "--apply"], home, data).returncode != 0
    assert not home.exists() and not data.exists()


def test_configured_marker_is_written(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    data = tmp_path / "data"
    r = _run(["--configured", "billing-api"], home, data)
    assert r.returncode == 0, r.stderr
    assert (data / "configured" / "billing-api").is_file()


def test_configure_creates_claude_md_and_enforce_marker(tmp_path, endpoint):
    home = tmp_path / "home"
    home.mkdir()
    data = tmp_path / "data"
    r = _run(["--server-url", endpoint, "--apply"], home, data)
    assert r.returncode == 0, r.stderr
    claude_md = home / ".claude" / "CLAUDE.md"
    assert claude_md.is_file()
    text = claude_md.read_text()
    assert "<!-- dev-playbook:start -->" in text
    assert "/dev-playbook:dev-playbook-init" in text
    assert (data / "enforce").is_file()


def test_configure_preserves_existing_claude_md_and_is_idempotent(tmp_path, endpoint):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    claude_md = home / ".claude" / "CLAUDE.md"
    claude_md.write_text("# My global rules\n\nKeep this.\n")
    data = tmp_path / "data"

    _run(["--server-url", endpoint, "--apply"], home, data)
    first = claude_md.read_text()
    assert "Keep this." in first
    assert first.count("<!-- dev-playbook:start -->") == 1

    _run(["--server-url", endpoint, "--apply"], home, data)
    second = claude_md.read_text()
    assert second.count("<!-- dev-playbook:start -->") == 1
    assert "Keep this." in second
