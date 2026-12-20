"""End-to-end contracts for the public install and agent-facing guidance."""

import re
import sqlite3
from pathlib import Path

import pytest
from starlette.testclient import TestClient

import scaffold_service
import server
from standards_store import StandardsStore
from tests.test_project_lookup import _build
from tools import workflow
from tools.common import POLICY, route_call

# Include ordinary phrasing, collisions with short triggers, and requests
# whose scope must not be elevated to publishing or operating production.
CASES = {
    "bug-fix": [
        "fix price rounding",
        "fix a crash on startup",
        "fix bug in retry",
        "broken startup",
        "Fix a race",
        "fix login",
        "it is not working",
        "handle a regression",
        "fix product pricing",
        "fix incorrect total",
    ],
    "new-feature": [
        "add pagination to /orders",
        "implement a filter",
        "build a report",
        "create a widget",
        "add feature flags",
        "implement feature A",
        "add search",
        "new feature for users",
        "please add an API",
        "add product lookup",
    ],
    "code-review": [
        "review a pull request",
        "PR 52",
        "code review",
        "review release readiness",
        "review public release readiness and MCP tools for AI agents",
        "Review a production hotfix",
        "review the security fix",
        "review the outage",
        "review changes without publishing",
        "review the refactor",
    ],
    "refactor": [
        "clean up the cache",
        "extract validation",
        "move code to module",
        "rename a class",
        "refactor payment code",
        "reorganize folders",
        "refactor UI",
        "extract a method",
        "clean up tests",
        "rename component",
    ],
    "dependency-upgrade": [
        "upgrade a dependency",
        "upgrade dependency",
        "bump version",
        "update package",
        "add a library",
        "bump the version of axios",
        "update the package",
        "add library foo",
        "upgrade the dependency in UI",
        "bump version of lib",
    ],
    "security-fix": [
        "patch a CVE",
        "fix a security vulnerability",
        "fix secret leak",
        "security fix for login",
        "exposed keys",
        "CVE-2026-1234",
        "patch vulnerability",
        "investigate a secret leak",
        "exposed data",
        "handle security fix",
    ],
    "hotfix": [
        "urgent fix for production",
        "hotfix auth",
        "hotfix billing",
        "production down",
        "sev 1 mitigation",
        "urgent fix for issue 42",
        "prepare hotfix",
        "production down now",
        "emergency hotfix",
        "urgent fix",
    ],
    "incident-response": [
        "investigate outage",
        "incident triage",
        "postmortem for yesterday",
        "on call handoff",
        "handle incident",
        "outage in payments",
        "hold a postmortem",
        "on-call report",
        "incident response",
        "document outage",
    ],
    "release": [
        "publish a release",
        "cut a release",
        "ship a version",
        "publish package",
        "release 3.0",
        "publish artifact",
        "publish version 1.0",
        "ship version 1",
        "prepare release",
        "cut the release",
    ],
    None: [
        "release notes for 1.0",
        "assess release readiness",
        "improve performance",
        "fix several typos",
        "xyzzy",
        "do not publish",
        "don't release",
        "add",
        "version",
        "avoid a hotfix",
        "crash and refactor",
        "price and product",
        "several suggestions",
        "fix and add things",
    ],
}


@pytest.fixture(scope="module")
def workflow_rows(tmp_path_factory):
    import asyncio

    async def load():
        store = StandardsStore(tmp_path_factory.mktemp("intents") / "cases.db")
        await store.init()
        await scaffold_service.scaffold_project(store, languages=["typescript"], project="billing")
        return await store.list_files("billing")

    return asyncio.run(load())


@pytest.mark.parametrize(
    ("intent", "expected"), [(prompt, key) for key, items in CASES.items() for prompt in items]
)
def test_intent_selection(workflow_rows, intent, expected):
    chosen = workflow.match_workflow(workflow_rows, intent)
    assert (Path(chosen.relative_path).stem if chosen else None) == expected


async def test_six_pack_roundtrips_and_outcomes(tmp_path, monkeypatch):
    db = StandardsStore(tmp_path / "multi.db")
    await db.init()
    monkeypatch.setattr(server, "standards_store", db)
    monkeypatch.setattr(server, "metrics_store", None)
    monkeypatch.setattr(POLICY, "auth_enabled", False)
    monkeypatch.setattr(POLICY, "scaffold_enabled", True)

    async def call(tool, **kw):
        return await server.call_tool("playbook_" + tool, dict(project="billing", **kw))

    request = dict(
        languages=["python", "go", "typescript", "java", "kotlin", "rust"],
        placeholders={
            "package": "org.acme",
            "module": "example.org/shop",
            "crate": "shop",
            "python_package": "shop",
        },
    )
    preview = await call("scaffold_standards", **request)
    assert not preview.isError and not await db.list_projects()
    approved = preview.structuredContent["preview_id"]
    saved = await call("scaffold_standards", **request, dry_run=False, preview_id=approved)
    assert not saved.isError
    assert (await call("scaffold_standards", **request, dry_run=False, preview_id=approved)).isError
    first = await call("find_standards", top_k=50)
    assert first.structuredContent["total"] == 54
    assert first.structuredContent["next_offset"] == 50
    last = await call("find_standards", top_k=50, offset=50)
    assert "next_offset" not in last.structuredContent
    listed = first.content[0].text + last.content[0].text
    for row in await db.list_files("billing"):
        command = route_call("billing", row.relative_path)
        assert command in listed
        args = dict(re.findall(r'(\w+)="([^"]*)"', command))
        result = await server.call_tool(command.split("(")[0], args)
        assert not result.isError
        assert f"`{row.relative_path}` in project" in result.content[0].text
    assert (await call("get_patterns", name="use-case")).isError
    assert (await call("get_gates", language="swift")).isError
    assert (await call("get_standards", language="swift")).isError
    assert (await call("get_workflow", name="release", intent="review")).isError
    assert not (await call("find_standards", query="nonexistentxyz")).isError


@pytest.mark.parametrize("auth", [False, True])
async def test_admin_wizard_token_and_transport(tmp_path, auth):
    app, store = await _build(tmp_path, auth_enabled=auth)
    with TestClient(app) as client:
        assert client.get("/login").status_code == 200
        data = {"username": "admin", "password": "adminpw", "_csrf": client.cookies["csrf_token"]}
        assert client.post("/login", data=data, follow_redirects=False).status_code == 303
        assert client.get("/dashboard/standards/new-project").status_code == 200
        assert client.post("/auth/token", json={}).status_code == 401
        minted = client.post("/auth/login", json=data).json()
        assert minted["expires_at"]
        token = minted["token"]
        headers = {"Authorization": "Bearer " + token}
        assert client.post("/auth/token", headers=headers, json={}).status_code == 200
        assert (
            client.post("/auth/token", headers=headers, json={"expires_in_days": -5}).status_code
            == 400
        )
        assert client.post("/mcp", headers={"Origin": "https://other.invalid"}).status_code == 403
        if auth:
            assert client.post("/mcp").status_code == 401
        response = client.post(
            "/mcp",
            headers={**headers, "Accept": "application/json, text/event-stream"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert response.status_code == 200, response.text
        assert len(response.json()["result"]["tools"]) == 9
        issued = client.post(
            "/dashboard/tokens/generate", data={"_csrf": data["_csrf"], "expires_in_days": "5"}
        )
        assert issued.status_code == 200
        secret = re.search(r"<code[^>]*>([\w-]{43})</code>", issued.text)[1]
        assert issued.headers["cache-control"] == "no-store"
        assert await store.resolve_token(secret)
        assert secret not in client.get("/dashboard/tokens").text
        assert token not in client.get("/dashboard/setup").text
        with sqlite3.connect(store.path) as conn:
            stored = conn.execute("SELECT token FROM tokens").fetchall()
        assert all(t.startswith("sha256:") for (t,) in stored)
        assert await store.resolve_token(stored[0][0]) is None
        token_id = re.search(r'name="token_id" value="([a-f0-9]+)"', issued.text)[1]
        client.post("/dashboard/tokens/revoke", data={"_csrf": data["_csrf"], "token_id": token_id})
        assert await store.resolve_token(secret) is None


async def test_token_migration(tmp_path):
    from auth import AuthStore

    store = AuthStore(tmp_path / "legacy.db")
    await store.init()
    user = await store.create_user("legacy", "testpw", "user")
    with sqlite3.connect(store.path) as conn:
        conn.execute(
            "INSERT INTO tokens(token,user_id,created_at,token_type) VALUES(?,?,?,?)",
            ("old-value", user["id"], "2026-01-01", "mcp"),
        )
    await store.init()
    await store.init()
    assert await store.resolve_token("old-value")
    await store.revoke_token("old-value")
    assert await store.resolve_token("old-value") is None


async def test_default_state_and_config(tmp_path, monkeypatch):
    monkeypatch.delenv("MCP_DB_PATH", raising=False)
    monkeypatch.delenv("MCP_STANDARDS_SEED", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(server, "__file__", str(tmp_path / "server.py"))
    assert server._resolve_db_path() == tmp_path / "dev-playbook" / "metrics.db"
    assert server._resolve_standards_seed_path() is None
    monkeypatch.setenv("MCP_AUTH", "invalid")
    with pytest.raises(SystemExit):
        server.load_mcp_config()
    monkeypatch.setenv("MCP_AUTH", "false")
    monkeypatch.setenv("MCP_HOST", "0.0.0.0")
    monkeypatch.delenv("MCP_LOCAL_CONTAINER", raising=False)
    with pytest.raises(SystemExit, match="shared listener"):
        await server._serve()
    assert not (tmp_path / "dev-playbook" / "metrics.db").exists()


def test_shared_write_requires_opt_in(tmp_path, monkeypatch):
    config = tmp_path / "server.toml"
    monkeypatch.setenv("MCP_CONFIG", str(config))
    monkeypatch.delenv("MCP_SCAFFOLD", raising=False)
    config.write_text("[enable]\nauth = true")
    assert server.load_mcp_config().scaffold_enabled
    assert not server.load_mcp_config(shared=True).scaffold_enabled
    monkeypatch.setenv("MCP_SCAFFOLD", "true")
    assert server.load_mcp_config(shared=True).scaffold_enabled
    config.write_text('[enable]\nauth = "false"')
    with pytest.raises(SystemExit, match="TOML boolean"):
        server.load_mcp_config(shared=True)


async def test_local_listener_validates_host(tmp_path):
    app, _ = await _build(tmp_path, auth_enabled=False, local_only=True)
    with TestClient(app) as client:
        for host in ("127.0.0.1:8420", "localhost", "[::1]:3000"):
            assert client.get("/healthz", headers={"Host": host}).status_code == 200
        headers = {"Host": "other.invalid", "Origin": "http://other.invalid"}
        assert client.get("/healthz", headers=headers).status_code == 403
