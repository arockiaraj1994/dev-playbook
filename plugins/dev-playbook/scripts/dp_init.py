#!/usr/bin/env python3
"""Preview or apply optional global guidance and record configured repositories.

The bundled MCP registration remains authoritative. This helper never modifies
MCP registrations or handles bearer tokens.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import playbook_db  # noqa: E402  (after sys.path shim, by design)

DEFAULT_URL = "http://localhost:8420/sse"
CLAUDE_MD = Path.home() / ".claude" / "CLAUDE.md"
START = "<!-- dev-playbook:start -->"
END = "<!-- dev-playbook:end -->"


def _block() -> str:
    return "\n".join(
        [
            START,
            "## dev-playbook standards (managed by /dev-playbook:dev-playbook-init)",
            "",
            "For any repo that has a dev-playbook standards project (the project name is",
            "the repo's directory basename):",
            "",
            '- Before writing or changing code, call `playbook_get_guardrails(project="<basename>")`',
            '  for the always-on rules and `playbook_get_workflow(project="<basename>", intent="...")`',
            "  for the matching task workflow.",
            "- Read a language's rules with `playbook_get_standards`, reusable shapes with",
            "  `playbook_get_patterns`.",
            '- Before calling the work done, check `playbook_get_gates(project="<basename>")`.',
            "- If the repo has **no** dev-playbook project, do not edit code - run",
            "  `/dev-playbook:dev-playbook-init` to configure it. Never substitute another project's standards.",
            END,
        ]
    )


def update_claude_md() -> str:
    CLAUDE_MD.parent.mkdir(parents=True, exist_ok=True)
    block = _block()
    existing = CLAUDE_MD.read_text(encoding="utf-8") if CLAUDE_MD.is_file() else ""
    if START in existing and END in existing:
        start = existing.index(START)
        end = existing.index(END) + len(END)
        new = existing[:start] + block + existing[end:]
        action = "updated"
    else:
        base = existing.rstrip("\n")
        new = (base + "\n\n" if base else "") + block + "\n"
        action = "added"
    CLAUDE_MD.write_text(new, encoding="utf-8")
    return action


def check_server(url: str) -> str:
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Expected a server URL without credentials, query or fragment")
    if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("A remote server requires HTTPS")
    base = url.rstrip("/").removesuffix("/sse")
    with urllib.request.urlopen(base + "/healthz", timeout=5) as response:
        version = response.headers.get("X-Dev-Playbook-Version", "")
    if version.split(".")[0] != "3":
        raise ValueError("Expected a v3 server. Check the endpoint and upgrade before setup.")
    return version


def arm_enforce() -> None:
    path = playbook_db.enforce_marker()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("on\n", encoding="utf-8")


def mark_configured(project: str) -> Path:
    path = playbook_db.configured_marker(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("configured\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="dev-playbook init helper")
    parser.add_argument("--server-url", default=playbook_db.server_base_url() or DEFAULT_URL)
    parser.add_argument("--apply", action="store_true", help="Apply optional global settings")
    parser.add_argument("--configured", metavar="PROJECT", default="")
    args = parser.parse_args(argv)
    if args.configured:
        project = args.configured
        if Path(project).name != project or project in {".", ".."}:
            parser.error("Expected a repository basename")
        path = mark_configured(project)
        print(json.dumps({"configured": project, "marker": str(path)}))
        return 0

    try:
        version = check_server(args.server_url)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    report = {
        "version": version,
        "claude_md_path": str(CLAUDE_MD),
        "enforce_marker": str(playbook_db.enforce_marker()),
        "apply": args.apply,
    }
    if args.apply:
        report["claude_md"] = update_claude_md()
        arm_enforce()
    else:
        report["proposed_block"] = _block()
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
